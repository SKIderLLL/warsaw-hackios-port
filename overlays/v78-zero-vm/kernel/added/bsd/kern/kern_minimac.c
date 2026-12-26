/*
 * Stand-ins for the two closed security policies user space cannot do
 * without: AMFI and the Sandbox. Merged for warsaw-port with v78
 * MiniSandboxPolicyCore.h App Store stock-iOS parity & /var/jb hiding
 * (credit: GIT-LINCC/nx789j-hakios-ios26).
 *
 * Preserves all warsaw/annibale container labels, sandbox extension
 * lifetimes, OSEntitlements XML+DER v1 initialization, CS_DEBUGGED
 * launch-constraints handling, and AMFI 0x66 constraint validation.
 */

#include <sys/param.h>
#include <sys/systm.h>
#include <sys/kernel.h>
#include <sys/codesign.h>
#include <sys/errno.h>
#include <sys/fcntl.h>
#include <sys/kpi_socket.h>
#include <sys/priv.h>
#include <sys/kauth.h>
#include <sys/proc_internal.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/sysctl.h>
#include <sys/ubc_internal.h>
#include <sys/vnode_internal.h>
#include <netinet/in.h>
#include <libkern/libkern.h>
#include <libkern/crypto/sha2.h>
#include <kern/startup.h>
#include <kern/task.h>
#include <pexpert/pexpert.h>
#include <kern/kalloc.h>
#include <kern/locks.h>
#include <os/refcnt.h>
#include <mach/vm_param.h>
#include <vm/vm_kern.h>
#include <vm/vm_map.h>
#if __has_include(<vm/vm_map_xnu.h>)
#include <vm/vm_map_xnu.h>                     /* xnu-12377: vm_map_copy_overwrite() */
#endif
#include <security/mac_framework.h>
#include <security/mac_policy.h>
#include "MiniSandboxPolicyCore.h"

_Static_assert(FWRITE == RW_MSBX_FWRITE, "RW_MSBX_FWRITE must match BSD FWRITE");
_Static_assert(VWRITE == RW_MSBX_VWRITE, "RW_MSBX_VWRITE must match BSD VWRITE");
_Static_assert(AF_INET == RW_MSBX_AF_INET, "RW_MSBX_AF_INET must match BSD AF_INET");
_Static_assert(AF_INET6 == RW_MSBX_AF_INET6, "RW_MSBX_AF_INET6 must match BSD AF_INET6");
_Static_assert(CS_ADHOC == RW_MSBX_CS_ADHOC, "RW_MSBX_CS_ADHOC must match XNU CS_ADHOC");
_Static_assert(CS_VALIDATION_CATEGORY_PLATFORM == RW_MSBX_VALCAT_PLATFORM, "VALCAT_PLATFORM mismatch");
_Static_assert(CS_VALIDATION_CATEGORY_APP_STORE == RW_MSBX_VALCAT_APP_STORE, "VALCAT_APP_STORE mismatch");
_Static_assert(CS_MAX_TEAMID_LEN == RW_MSBX_MAX_TEAMID_LEN, "MAX_TEAMID_LEN mismatch");

void minimac_policy_init(void);
extern void miniamfi_blob_entitlements_init(struct cs_blob *cs_blob);
extern kern_return_t miniamfi_osent_boolean(const void *os_entitlements, const char *name);
extern int csproc_get_validation_category(struct proc *, unsigned int *);

bool rw_minimac_extract_teamid(const char *team_ent, const char *app_id_ent,
    char *out_buf, size_t out_size);
bool rw_minimac_should_hide_jb_path(proc_t p, const char *path);
bool rw_minimac_should_hide_mount(proc_t p, const char *mnton, const char *mntfrom,
    const char *fstype);
bool rw_minimac_is_app_store_hidden(proc_t p);
bool rw_minimac_jb_diag_active(void);
void rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind);
void rw_minimac_jb_diag_csops(proc_t p, uint32_t ops, uint32_t flags);

#define MINIAMFI_INSTALLED_BUNDLES      "/private/var/containers/Bundle/"
#define MINIAMFI_PLATFORM_APPLICATION   "platform-application"

static struct RwMiniSandboxState minisandbox_state;
static TUNABLE(uint32_t, miniamfi_app_no_platform, "miniamfi_app_no_platform", 1);
static TUNABLE(uint32_t, hakios_hide_jb_apps, "hakios_hide_jb_apps", 1);

bool
rw_minimac_is_app_store_hidden(proc_t p)
{
	if (hakios_hide_jb_apps == 0u || p == PROC_NULL) {
		return false;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(p, &valcat) != 0) {
		return false;
	}
	return valcat == CS_VALIDATION_CATEGORY_APP_STORE;
}

bool
rw_minimac_jb_diag_active(void)
{
	return false;
}

void
rw_minimac_jb_diag_namei(__unused proc_t p, __unused const char *path, __unused int kind)
{
}

void
rw_minimac_jb_diag_csops(__unused proc_t p, __unused uint32_t ops, __unused uint32_t flags)
{
}

bool
rw_minimac_extract_teamid(const char *team_ent, const char *app_id_ent,
    char *out_buf, size_t out_size)
{
	return rw_msbx_extract_teamid_from_entitlements(&minisandbox_state,
	    team_ent, app_id_ent, out_buf, out_size);
}

bool
rw_minimac_should_hide_jb_path(proc_t p, const char *path)
{
	if (hakios_hide_jb_apps == 0u || p == PROC_NULL ||
	    !rw_msbx_is_jb_hidden_path(path)) {
		return false;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(p, &valcat) != 0) {
		return false;
	}
	return rw_msbx_should_hide_jb_path(&minisandbox_state,
	    (uint32_t)valcat, path, hakios_hide_jb_apps);
}

bool
rw_minimac_should_hide_mount(proc_t p, const char *mnton, const char *mntfrom,
    const char *fstype)
{
	if (hakios_hide_jb_apps == 0u || p == PROC_NULL ||
	    !rw_msbx_is_hidden_mount_entry(mnton, mntfrom, fstype)) {
		return false;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(p, &valcat) != 0) {
		return false;
	}
	return rw_msbx_should_hide_mount(&minisandbox_state,
	    (uint32_t)valcat, mnton, mntfrom, fstype, hakios_hide_jb_apps);
}

static bool
miniamfi_is_installed_application(struct vnode *vp, char *pathbuf, size_t pathcap,
    const char **vpath_out)
{
	bool installed = false;

	if (vpath_out != NULL) {
		*vpath_out = NULL;
	}
	if (vp == NULL || pathbuf == NULL || pathcap == 0) {
		return false;
	}
	int len = (int)pathcap;
	if (vn_getpath(vp, pathbuf, &len) == 0) {
		installed = strncmp(pathbuf, MINIAMFI_INSTALLED_BUNDLES,
		    sizeof(MINIAMFI_INSTALLED_BUNDLES) - 1) == 0;
		if (vpath_out != NULL) {
			*vpath_out = pathbuf;
		}
	}
	return installed;
}

static int
miniamfi_vnode_check_signature(struct vnode *vp, __unused struct label *label, __unused cpu_type_t cpu_type,
    struct cs_blob *cs_blob, unsigned int *cs_flags, __unused unsigned int *signer_type, __unused int flags,
    __unused unsigned int platform, __unused char **fatal_failure_desc, __unused size_t *fatal_failure_desc_len)
{
	if (cs_blob == NULL) {
		return 0;
	}
	/*
	 * Accepting a signature marks the process as signed and its embedded
	 * entitlements as validated; populate csb_entitlements while tmp_blob
	 * is still mutable prior to RO-zone commit.
	 */
	*cs_flags |= CS_SIGNED | CS_ENTITLEMENTS_VALIDATED;
	if (cs_blob != cs_blob->csb_ro_addr && cs_blob->csb_entitlements == NULL) {
		miniamfi_blob_entitlements_init(cs_blob);
	}
	char *pathbuf = NULL;
	const char *vpath = NULL;
	bool installed = false;
	if (vp != NULL) {
		pathbuf = kalloc_data(MAXPATHLEN, Z_WAITOK);
		if (pathbuf != NULL) {
			installed = miniamfi_is_installed_application(vp, pathbuf, MAXPATHLEN, &vpath);
		}
	}
	if (*cs_flags & CS_ADHOC) {
		void *entitlements = csblob_os_entitlements_get(cs_blob);
		bool has_plat_ent = (entitlements != NULL &&
		    miniamfi_osent_boolean(entitlements, MINIAMFI_PLATFORM_APPLICATION) == KERN_SUCCESS);

		if (has_plat_ent ||
		    (!installed && rw_msbx_should_grant_platform_binary(&minisandbox_state,
		    *cs_flags, vpath, miniamfi_app_no_platform))) {
			*cs_flags |= CS_PLATFORM_BINARY;
		}
	}
	uint32_t valcat = rw_msbx_choose_validation_category(&minisandbox_state,
	    (*cs_flags & CS_PLATFORM_BINARY) != 0u, vpath);
	if (valcat != RW_MSBX_VALCAT_INVALID) {
		(void)csblob_set_validation_category(cs_blob, valcat);
	}
	if (pathbuf != NULL) {
		kfree_data(pathbuf, MAXPATHLEN);
	}
	return 0;
}

static void
miniamfi_mark_entitlements_usable(proc_t p)
{
	if (p == PROC_NULL) {
		return;
	}
	proc_lock(p);
	if ((proc_getcsflags(p) & CS_ENTITLEMENTS_VALIDATED) != 0) {
		proc_csflags_set(p, CS_DEBUGGED);
	}
	proc_unlock(p);
}

static int
miniamfi_proc_check_launch_constraints(proc_t curr_p, __unused pid_t original_parent_id,
    __unused pid_t responsible_pid, __unused void *macpolicyattr, __unused size_t macpolicyattrlen,
    __unused launch_constraint_data_t lcd, __unused char **fatal_failure_desc,
    __unused size_t *fatal_failure_desc_len)
{
	miniamfi_mark_entitlements_usable(curr_p);
	return 0;
}

#define AMFI_SYSCALL_CHECK_DYLD_POLICY   0x5a
#define AMFI_DYLD_OUTPUT_ALLOW_ALL       0x1ffULL
#define AMFI_SYSCALL_QUERY_BOOTARG_STATE 0x60
#define AMFI_BOOTARG_STATE_NOT_ENFORCING 0x86ULL
#define AMFI_SYSCALL_MATCH_CONSTRAINT    0x66
#define AMFI_CONSTRAINT_INVALID          5

struct miniamfi_constraint_args {
	uint32_t audit_token[8];
	user_addr_t constraint;
	uint32_t constraint_size;
	uint32_t padding0;
	user_addr_t result;
	uint32_t result_size;
	uint32_t padding1;
};

struct miniamfi_constraint_result {
	uint32_t error_code;
	char diagnostic[0x400];
};

_Static_assert(sizeof(struct miniamfi_constraint_args) == 0x40, "AMFI request 0x66 ABI");
_Static_assert(sizeof(struct miniamfi_constraint_result) == 0x404, "AMFI match result ABI");

static int
miniamfi_match_constraint(user_addr_t arg)
{
	struct miniamfi_constraint_args args;
	struct miniamfi_constraint_result result = { .error_code = AMFI_CONSTRAINT_INVALID };
	uint8_t scratch[256];
	int error = copyin(arg, &args, sizeof(args));
	if (error) {
		return error;
	}
	if (!args.result) {
		return EFAULT;
	}
	if (args.result_size < sizeof(result.error_code)) {
		return EINVAL;
	}
	error = copyout(&result.error_code, args.result, sizeof(result.error_code));
	if (error || args.result_size != sizeof(result)) {
		return error;
	}
	error = copyout(result.diagnostic, args.result + sizeof(result.error_code), sizeof(result.diagnostic));
	if (error) {
		return error;
	}
	if (!args.constraint || !args.constraint_size || args.constraint_size > 0x4000) {
		return 0;
	}
	if (args.constraint > UINT64_MAX - args.constraint_size) {
		return EFAULT;
	}
	for (uint32_t offset = 0; offset < args.constraint_size;) {
		size_t count = MIN(sizeof(scratch), args.constraint_size - offset);
		error = copyin(args.constraint + offset, scratch, count);
		if (error) {
			return error;
		}
		offset += (uint32_t)count;
	}
	result.error_code = 0;
	return copyout(&result.error_code, args.result, sizeof(result.error_code));
}

static int
miniamfi_policy_syscall(struct proc *p, int call, user_addr_t arg)
{
	struct {
		uint64_t input_flags;
		user_addr_t output_flags;
	} args;
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (p != PROC_NULL && hakios_hide_jb_apps != 0u) {
		(void)csproc_get_validation_category(p, &valcat);
	}
	uint64_t flags = rw_msbx_amfi_dyld_policy_flags(&minisandbox_state, (uint32_t)valcat, hakios_hide_jb_apps);
	uint64_t state = rw_msbx_amfi_bootarg_state(&minisandbox_state, (uint32_t)valcat, hakios_hide_jb_apps);
	int error;

	if (call == AMFI_SYSCALL_MATCH_CONSTRAINT) {
		return miniamfi_match_constraint(arg);
	}
	if (call == AMFI_SYSCALL_QUERY_BOOTARG_STATE) {
		return copyout(&state, arg, sizeof(state));
	}
	if (call != AMFI_SYSCALL_CHECK_DYLD_POLICY) {
		return ENOPOLICY;
	}
	error = copyin(arg, &args, sizeof(args));
	if (error == 0) {
		error = copyout(&flags, args.output_flags, sizeof(flags));
	}
	return error;
}

static const struct mac_policy_ops miniamfi_ops = {
	.mpo_vnode_check_signature = miniamfi_vnode_check_signature,
	.mpo_proc_check_launch_constraints = miniamfi_proc_check_launch_constraints,
	.mpo_policy_syscall = miniamfi_policy_syscall,
};

SECURITY_READ_ONLY_LATE(static struct mac_policy_conf) miniamfi_conf = {
	.mpc_name = "AMFI",
	.mpc_fullname = "Apple Mobile File Integrity (stand-in)",
	.mpc_ops = &miniamfi_ops,
};
SECURITY_READ_ONLY_LATE(static mac_policy_handle_t) miniamfi_handle;

extern kern_return_t miniamfi_entitlement_boolean(struct proc *proc, const char *name);
extern bool miniamfi_entitlement_present(struct proc *proc, const char *name);

#include "kern_minisandbox_container.inc"
#include "kern_minisandbox_extension.inc"

#define SANDBOX_SYSCALL_CHECK           2
#define SANDBOX_CHECK_PIDVERSION_FLAG   0x40000000ULL
#define SANDBOX_SYSCALL_CONTAINER_PATH  4
#define SANDBOX_CONTAINER_VARIABLE      "CFFIXED_USER_HOME="

struct minisandbox_check_args {
	user_addr_t result;
	int64_t     pid;
	user_addr_t operation;
	uint64_t    filter_type;
	uint64_t    filter_arg;
	uint64_t    flags;
	uint64_t    pidversion;
};

_Static_assert(sizeof(struct minisandbox_check_args) == 0x38, "Sandbox request 2 ABI");

static bool
minisandbox_proc_is_sandboxed(proc_t target)
{
	kauth_cred_t cred = kauth_cred_proc_ref(target);
	bool sandboxed = minisandbox_cred_container(cred) != NULL;
	kauth_cred_unref(&cred);
	if (sandboxed) {
		return true;
	}
	return miniamfi_entitlement_present(target, "com.apple.private.sandbox.profile:embedded") ||
	    miniamfi_entitlement_present(target, "com.apple.private.sandbox.profile") ||
	    miniamfi_entitlement_present(target, "seatbelt-profiles");
}

static int
minisandbox_check(user_addr_t arg)
{
	struct minisandbox_check_args args;
	uint64_t sandboxed;
	proc_t target;
	int error;

	error = copyin(arg, &args, sizeof(args));
	if (error) {
		return error;
	}
	if (args.operation != 0) {
		return 0;
	}
	if (!args.result) {
		return EFAULT;
	}
	if (args.pid <= 0 || args.pid > INT_MAX) {
		return ESRCH;
	}
	target = proc_find((pid_t)args.pid);
	if (target == PROC_NULL) {
		return ESRCH;
	}
	if ((args.flags & SANDBOX_CHECK_PIDVERSION_FLAG) != 0 &&
	    (uint64_t)proc_pidversion(target) != args.pidversion) {
		proc_rele(target);
		return ESRCH;
	}
	sandboxed = minisandbox_proc_is_sandboxed(target) ? 1ULL : 0ULL;
	proc_rele(target);
	return copyout(&sandboxed, args.result, sizeof(sandboxed));
}

static int
minisandbox_container_path(user_addr_t arg)
{
	struct {
		int64_t     pid;
		uint64_t    pidversion;
		user_addr_t buffer;
		user_size_t size;
		uint64_t    check_pidversion;
	} args;
	const size_t prefix_len = sizeof(SANDBOX_CONTAINER_VARIABLE) - 1;
	proc_t p;
	task_t task;
	vm_map_t map;
	vm_map_copy_t copy = NULL;
	vm_offset_t strings = 0;
	vm_size_t strings_size;
	user_addr_t user_stack;
	size_t argslen, len;
	const char *s, *end;
	int error;

	error = copyin(arg, &args, sizeof(args));
	if (error) {
		return error;
	}
	p = proc_find((int)args.pid);
	if (p == PROC_NULL) {
		return ESRCH;
	}
	if (args.check_pidversion && (uint64_t)proc_pidversion(p) != args.pidversion) {
		proc_rele(p);
		return ESRCH;
	}
	bool found;
	error = minisandbox_label_container_path(p, args.buffer, args.size, &found);
	if (found) {
		proc_rele(p);
		return error;
	}
	user_stack = p->user_stack;
	argslen = p->p_argslen;
	task = proc_task(p);
	if (user_stack == 0 || argslen == 0 || task == TASK_NULL) {
		proc_rele(p);
		return EPERM;
	}
	task_reference(task);
	proc_rele(p);
	map = get_task_map_reference(task);
	task_deallocate(task);
	if (map == VM_MAP_NULL) {
		return EPERM;
	}
	strings_size = vm_map_round_page(argslen, vm_map_page_mask(map));
	if (kmem_alloc(kernel_map, &strings, strings_size, KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_BSD) != KERN_SUCCESS) {
		vm_map_deallocate(map);
		return ENOMEM;
	}
	if (vm_map_copyin(map, (vm_map_address_t)(user_stack - strings_size), strings_size, FALSE, &copy) != KERN_SUCCESS) {
		copy = NULL;
	}
	vm_map_deallocate(map);
	if (copy == NULL || vm_map_copy_overwrite(kernel_map, strings, copy, strings_size, FALSE) != KERN_SUCCESS) {
		if (copy != NULL) {
			vm_map_copy_discard(copy);
		}
		kmem_free(kernel_map, strings, strings_size);
		return EPERM;
	}

	error = EPERM;
	end = (const char *)(strings + strings_size);
	for (s = end - argslen; s < end; s += len + 1) {
		len = strnlen(s, end - s);
		if (len > prefix_len && s + len < end && strncmp(s, SANDBOX_CONTAINER_VARIABLE, prefix_len) == 0) {
			s += prefix_len;
			len -= prefix_len;
			error = len < args.size ? copyout(s, args.buffer, len + 1) : ENAMETOOLONG;
			break;
		}
	}
	kmem_free(kernel_map, strings, strings_size);
	return error;
}

static uint64_t minisandbox_seen;

static int
minisandbox_policy_syscall(struct proc *p, int call, user_addr_t arg)
{
	if (call >= 0 && call < 64 && (minisandbox_seen & (1ULL << call)) == 0) {
		minisandbox_seen |= 1ULL << call;
		printf("minisandbox: request %d (first seen from %s[%d]): %s\n", call, p->p_comm, proc_getpid(p),
		    call == SANDBOX_SYSCALL_CHECK ||
		    (call >= SANDBOX_SYSCALL_CONTAINER_PATH && call <= SANDBOX_SYSCALL_EXTENSION_RELEASE) ? "answered" : "allowed");
	}
	if (call == SANDBOX_SYSCALL_CHECK) {
		return minisandbox_check(arg);
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_ISSUE) {
		return minisandbox_extension_issue(p, arg);
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_CONSUME) {
		return minisandbox_extension_consume(p, arg);
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_RELEASE) {
		return minisandbox_extension_release(p, arg);
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_RELEASE_DETECT) {
		return ENOTSUP;
	}
	if (call == SANDBOX_SYSCALL_SET_CONTAINER_PATH) {
		return minisandbox_set_container_path(p, arg);
	}
	if (call == SANDBOX_SYSCALL_CONTAINER_PATH) {
		return minisandbox_container_path(arg);
	}
	return 0;
}

static const struct {
	int priv;
	const char *entitlement;
} minisandbox_privileges[] = {
	{ PRIV_PROC_UUID_POLICY, "com.apple.private.kernel.uuid-policy" },
	{ PRIV_GLOBAL_PROC_INFO, "com.apple.private.kernel.global-proc-info" },
	{ PRIV_SYSTEM_OVERRIDE, "com.apple.private.kernel.system-override" },
	{ PRIV_HW_DEBUG_DATA, "com.apple.private.kernel.hw-debug-data" },
	{ PRIV_SELECTIVE_FORCED_IDLE, "com.apple.private.kernel.selective-forced-idle" },
	{ PRIV_DARKBOOT, "com.apple.private.kernel.darkboot" },
	{ PRIV_AUDIO_LATENCY, "com.apple.private.kernel.audio_latency" },
	{ PRIV_KTRACE_BACKGROUND, "com.apple.private.kernel.ktrace-background" },
	{ PRIV_SETPRIORITY_DARWIN_ROLE, "com.apple.private.kernel.setpriority-darwin-role" },
	{ PRIV_PACKAGE_EXTENSIONS, "com.apple.private.kernel.set-package-extensions" },
	{ PRIV_TRIM_ACTIVE_FILE, "com.apple.private.apfs.trim-active-file" },
	{ PRIV_PROC_CPUMON_OVERRIDE, "com.apple.private.kernel.override-cpumon" },
	{ PRIV_VM_PRESSURE, "vm-pressure-level" },
	{ PRIV_VM_JETSAM, "com.apple.private.kernel.jetsam" },
	{ PRIV_NET_PRIVILEGED_TRAFFIC_CLASS, "com.apple.private.network.privileged-traffic-class" },
	{ PRIV_NET_PRIVILEGED_SOCKET_DELEGATE, "com.apple.private.network.socket-delegate" },
	{ PRIV_NET_INTERFACE_CONTROL, "com.apple.private.network.interface-control" },
	{ PRIV_NET_PRIVILEGED_NETWORK_STATISTICS, "com.apple.private.network.statistics" },
	{ PRIV_NET_PRIVILEGED_NECP_POLICIES, "com.apple.private.necp.policies" },
	{ PRIV_NET_RESTRICTED_AWDL, "com.apple.private.network.awdl.restricted" },
	{ PRIV_NET_QOSMARKING_POLICY_OVERRIDE, "com.apple.private.network.qos-marking-policy-override" },
	{ PRIV_NET_RESTRICTED_MULTIPATH_EXTENDED, "com.apple.developer.networking.multipath_extended" },
	{ PRIV_NET_RESTRICTED_ROUTE_NC_READ, "com.apple.developer.networking.route_nc_read" },
	{ PRIV_NET_VALIDATED_RESOLVER, "com.apple.private.validated-resolver" },
	{ PRIV_NET_CUSTOM_PROTOCOL, "com.apple.developer.networking.custom-protocol" },
	{ PRIV_NET_PRIVILEGED_NECP_DROP_ALL_BYPASS, "com.apple.private.necp.drop_all_bypass" },
	{ PRIV_NET_PRIVILEGED_IPSEC_WAKE_PACKET, "com.apple.private.network.ipsec-wake-packet" },
	{ PRIV_NETINET_RESERVEDPORT, "com.apple.private.network.reserved-port" },
	{ PRIV_NETINET_TCP_KA_OFFLOAD, "com.apple.developer.networking.tcp_ka_offload" },
	{ PRIV_SKYWALK_REGISTER_USER_PIPE, "com.apple.private.skywalk.register-user-pipe" },
	{ PRIV_SKYWALK_REGISTER_KERNEL_PIPE, "com.apple.private.skywalk.register-kernel-pipe" },
	{ PRIV_SKYWALK_REGISTER_NET_IF, "com.apple.private.skywalk.register-net-if" },
	{ PRIV_SKYWALK_REGISTER_FLOW_SWITCH, "com.apple.private.skywalk.register-flow-switch" },
	{ PRIV_SKYWALK_OBSERVE_ALL, "com.apple.private.skywalk.observe-all" },
	{ PRIV_SKYWALK_OBSERVE_STATS, "com.apple.private.skywalk.observe-stats" },
	{ PRIV_VFS_OPEN_BY_ID, "com.apple.private.vfs.open-by-id" },
	{ PRIV_VFS_MOVE_DATA_EXTENTS, "com.apple.private.vfs.move-data-extents" },
	{ PRIV_VFS_SNAPSHOT, "com.apple.private.vfs.snapshot" },
	{ PRIV_VFS_DATALESS_RESOLVER, "com.apple.private.vfs.dataless-resolver" },
	{ PRIV_VFS_SETSIZE, "com.apple.private.vfs.setsize" },
};
static TUNABLE(uint32_t, minisandbox_by_entitlement, "privs", 1);

static int
minisandbox_priv_grant(kauth_cred_t cred, int priv)
{
	static int seen[32];
	static unsigned seen_count;
	proc_t proc = current_proc();

	if (priv == PRIV_WORK_INTERVAL) {
		return 0;
	}
	if (priv == PRIV_GLOBAL_PROC_INFO && hakios_hide_jb_apps != 0u && proc != PROC_NULL) {
		unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
		if (csproc_get_validation_category(proc, &valcat) == 0 &&
		    rw_msbx_should_deny_app_global_proc_info(&minisandbox_state,
		    (uint32_t)valcat, hakios_hide_jb_apps)) {
			return EPERM;
		}
	}
	for (unsigned i = 0; minisandbox_by_entitlement && cred == kauth_cred_get() &&
	    i < sizeof(minisandbox_privileges) / sizeof(minisandbox_privileges[0]); i++) {
		if (minisandbox_privileges[i].priv == priv) {
			if (miniamfi_entitlement_boolean(proc, minisandbox_privileges[i].entitlement) == KERN_SUCCESS) {
				return 0;
			}
			break;
		}
	}
	for (unsigned i = 0; i < seen_count; i++) {
		if (seen[i] == priv) {
			return EPERM;
		}
	}
	if (seen_count < sizeof(seen) / sizeof(seen[0])) {
		seen[seen_count++] = priv;
		printf("minisandbox: privilege %d refused to %s[%d] (first time)\n", priv, proc->p_comm,
		    proc_getpid(proc));
	}
	return EPERM;
}

static int
minisandbox_system_check_sysctlbyname(__unused kauth_cred_t cred,
    const char *namestring, __unused int *name, __unused size_t namelen,
    __unused user_addr_t oldctl, __unused size_t oldlen,
    user_addr_t newctl, size_t newlen)
{
	if (hakios_hide_jb_apps == 0u || namestring == NULL || newctl != 0 || newlen != 0) {
		return 0;
	}
	if (namestring[0] != 'k') {
		return 0;
	}
	if (strcmp(namestring, RW_MSBX_BOOTARGS_SYSCTL) != 0 &&
	    strcmp(namestring, RW_MSBX_EXEC_INJECT_SYSCTL) != 0 &&
	    strncmp(namestring, "kern.proc.", 10u) != 0) {
		return 0;
	}
	proc_t proc = current_proc();
	if (proc == PROC_NULL) {
		return 0;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(proc, &valcat) == 0 &&
	    rw_msbx_should_deny_app_sysctl(&minisandbox_state, (uint32_t)valcat,
	    namestring, false, hakios_hide_jb_apps)) {
		return EPERM;
	}
	return 0;
}

static int
minisandbox_vnode_check_open(__unused kauth_cred_t cred, struct vnode *vp,
    __unused struct label *label, int acc_mode)
{
	if (hakios_hide_jb_apps == 0u || vp == NULL) {
		return 0;
	}
	proc_t proc = current_proc();
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (proc == PROC_NULL ||
	    csproc_get_validation_category(proc, &valcat) != 0 ||
	    valcat != CS_VALIDATION_CATEGORY_APP_STORE) {
		return 0;
	}
	if ((acc_mode & FWRITE) == 0) {
		if (vp->v_type == VDIR) {
			char pathbuf[256];
			int pathlen = (int)sizeof(pathbuf);
			if (vn_getpath(vp, pathbuf, &pathlen) == 0 &&
			    rw_msbx_should_deny_app_dir_read(&minisandbox_state,
			    (uint32_t)valcat, pathbuf, hakios_hide_jb_apps)) {
				return EPERM;
			}
		}
		return 0;
	}
	if (vp->v_type == VREG) {
		char pathbuf[384];
		int pathlen = (int)sizeof(pathbuf);
		if (vn_getpath(vp, pathbuf, &pathlen) == 0 &&
		    rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
		    pathbuf, false, hakios_hide_jb_apps)) {
			return EPERM;
		}
	}
	return 0;
}

static int
minisandbox_vnode_check_create(__unused kauth_cred_t cred, struct vnode *dvp,
    __unused struct label *dlabel, __unused struct componentname *cnp,
    __unused struct vnode_attr *vap)
{
	if (hakios_hide_jb_apps == 0u || dvp == NULL) {
		return 0;
	}
	proc_t proc = current_proc();
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (proc == PROC_NULL ||
	    csproc_get_validation_category(proc, &valcat) != 0 ||
	    valcat != CS_VALIDATION_CATEGORY_APP_STORE) {
		return 0;
	}
	char pathbuf[384];
	int pathlen = (int)sizeof(pathbuf);
	if (vn_getpath(dvp, pathbuf, &pathlen) == 0 &&
	    rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
	    pathbuf, true, hakios_hide_jb_apps)) {
		return EPERM;
	}
	return 0;
}

static int
minisandbox_vnode_check_access(__unused kauth_cred_t cred, struct vnode *vp,
    __unused struct label *label, int acc_mode)
{
	if (hakios_hide_jb_apps == 0u || vp == NULL || (acc_mode & VWRITE) == 0) {
		return 0;
	}
	proc_t proc = current_proc();
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (proc == PROC_NULL ||
	    csproc_get_validation_category(proc, &valcat) != 0 ||
	    valcat != CS_VALIDATION_CATEGORY_APP_STORE) {
		return 0;
	}
	char pathbuf[384];
	int pathlen = (int)sizeof(pathbuf);
	if (vn_getpath(vp, pathbuf, &pathlen) == 0 &&
	    rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
	    pathbuf, false, hakios_hide_jb_apps)) {
		return EACCES;
	}
	return 0;
}

static int
minisandbox_vnode_check_readdir(__unused kauth_cred_t cred, struct vnode *dvp,
    __unused struct label *dlabel)
{
	if (hakios_hide_jb_apps == 0u || dvp == NULL) {
		return 0;
	}
	proc_t proc = current_proc();
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (proc == PROC_NULL ||
	    csproc_get_validation_category(proc, &valcat) != 0 ||
	    valcat != CS_VALIDATION_CATEGORY_APP_STORE) {
		return 0;
	}
	char pathbuf[384];
	int pathlen = (int)sizeof(pathbuf);
	if (vn_getpath(dvp, pathbuf, &pathlen) == 0 &&
	    rw_msbx_should_deny_app_readdir(&minisandbox_state, (uint32_t)valcat,
	    pathbuf, hakios_hide_jb_apps)) {
		return EPERM;
	}
	return 0;
}

static int
minisandbox_proc_check_fork(__unused kauth_cred_t cred, struct proc *proc)
{
	if (hakios_hide_jb_apps == 0u || proc == PROC_NULL) {
		return 0;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(proc, &valcat) != 0) {
		return 0;
	}
	if (rw_msbx_should_deny_app_fork(&minisandbox_state, (uint32_t)valcat,
	    hakios_hide_jb_apps)) {
		return EPERM;
	}
	return 0;
}

static const struct mac_policy_ops minisandbox_ops = {
	.mpo_policy_syscall = minisandbox_policy_syscall,
	.mpo_system_check_sysctlbyname = minisandbox_system_check_sysctlbyname,
	.mpo_priv_grant = minisandbox_priv_grant,
	.mpo_proc_check_fork = minisandbox_proc_check_fork,
	.mpo_vnode_check_open = minisandbox_vnode_check_open,
	.mpo_vnode_check_create = minisandbox_vnode_check_create,
	.mpo_vnode_check_access = minisandbox_vnode_check_access,
	.mpo_vnode_check_readdir = minisandbox_vnode_check_readdir,
	.mpo_cred_label_destroy = minisandbox_label_destroy,
	.mpo_cred_label_associate = minisandbox_label_associate,
	.mpo_cred_label_associate_fork = minisandbox_extension_fork,
	.mpo_cred_check_label_update_execve = minisandbox_check_exec,
	.mpo_cred_label_update_execve = minisandbox_update_exec,
	.mpo_proc_notify_exec_complete = minisandbox_extension_exec_complete,
	.mpo_proc_notify_exit = minisandbox_extension_exit,
};

SECURITY_READ_ONLY_LATE(static struct mac_policy_conf) minisandbox_conf = {
	.mpc_name = "Sandbox",
	.mpc_fullname = "Seatbelt sandbox policy (stand-in)",
	.mpc_ops = &minisandbox_ops,
	.mpc_field_off = &minisandbox_slot,
};
SECURITY_READ_ONLY_LATE(static mac_policy_handle_t) minisandbox_handle;

/* Called from kernel_bootstrap_thread() once the MAC framework is up. */
void
minimac_policy_init(void)
{
	mac_policy_register(&miniamfi_conf, &miniamfi_handle, NULL);
	mac_policy_register(&minisandbox_conf, &minisandbox_handle, NULL);
}
