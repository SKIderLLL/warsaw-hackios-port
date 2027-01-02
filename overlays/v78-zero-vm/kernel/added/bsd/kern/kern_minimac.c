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
_Static_assert(makedev(0, 0) == RW_MSBX_CONSOLE_RDEV, "RW_MSBX_CONSOLE_RDEV must match /dev/console");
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
/* Quiet routine success logs & deflect mobileassetd RestoreOS /dev/console flood by default;
 * boot-arg minisandbox_log=1 restores legacy verbose output. */
static TUNABLE(uint32_t, minisandbox_log_verbose, "minisandbox_log", 0);

/*
 * Opt-in per-process dual-ring probe audit (default off).
 * Enabled at runtime ONLY by root via sysctl hw.nx789j_jb_diag_comm=<procname>.
 *   - Ring A (hw.nx789j_jb_diag_log):  high-signal events (NH/NE/S/A/B/CS/F/W/K/X/R/C/M/P/O/I)
 *   - Ring B (hw.nx789j_jb_diag_log2): missing-path probes (NX) so ENOENT storms never evict Ring A
 * Lock-free, allocation-free, zero PII.
 */
#define RW_JB_DIAG_SLOTS 64u
#define RW_JB_DIAG_ENTRY_LEN 64u

static char rw_jb_diag_comm[32];
static uint32_t rw_jb_diag_enabled;
static uint32_t rw_jb_diag_count;
static uint32_t rw_jb_diag_total;
static char rw_jb_diag_ring[RW_JB_DIAG_SLOTS][RW_JB_DIAG_ENTRY_LEN];
static uint32_t rw_jb_diag2_count;
static uint32_t rw_jb_diag2_total;
static char rw_jb_diag2_ring[RW_JB_DIAG_SLOTS][RW_JB_DIAG_ENTRY_LEN];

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
	return __atomic_load_n(&rw_jb_diag_enabled, __ATOMIC_RELAXED) != 0u;
}

static bool
rw_jb_diag_proc_matches(proc_t p)
{
	if (p == PROC_NULL || __atomic_load_n(&rw_jb_diag_enabled, __ATOMIC_RELAXED) == 0u) {
		return false;
	}
	if (rw_jb_diag_comm[0] == '\0') {
		return false;
	}
	return strcmp(p->p_comm, rw_jb_diag_comm) == 0 ||
	    strcmp(p->p_name, rw_jb_diag_comm) == 0;
}

static void
rw_jb_diag_push_ring(char ring[RW_JB_DIAG_SLOTS][RW_JB_DIAG_ENTRY_LEN],
    uint32_t *cntp, uint32_t *totp, char tag, char verdict, const char *detail)
{
	if (detail == NULL || detail[0] == '\0') {
		detail = "-";
	}
	char line[RW_JB_DIAG_ENTRY_LEN];
	line[0] = tag;
	line[1] = verdict;
	line[2] = ':';
	size_t i = 3u;
	for (size_t j = 0u; detail[j] != '\0' && i + 1u < sizeof(line); j++) {
		unsigned char c = (unsigned char)detail[j];
		line[i++] = (c >= 0x20u && c < 0x7fu) ? (char)c : '?';
	}
	line[i] = '\0';

	(void)__atomic_add_fetch(totp, 1u, __ATOMIC_RELAXED);
	uint32_t cnt = __atomic_load_n(cntp, __ATOMIC_ACQUIRE);
	if (cnt > RW_JB_DIAG_SLOTS) {
		cnt = RW_JB_DIAG_SLOTS;
	}
	for (uint32_t s = 0u; s < cnt; s++) {
		if (strncmp(ring[s], line, RW_JB_DIAG_ENTRY_LEN) == 0) {
			return;
		}
	}
	uint32_t slot = __atomic_fetch_add(cntp, 1u, __ATOMIC_ACQ_REL);
	if (slot < RW_JB_DIAG_SLOTS) {
		memcpy(ring[slot], line, i + 1u);
	}
}

static void
rw_jb_diag_push(char tag, char verdict, const char *detail)
{
	rw_jb_diag_push_ring(rw_jb_diag_ring, &rw_jb_diag_count, &rw_jb_diag_total,
	    tag, verdict, detail);
}

static void
rw_jb_diag_push_miss(const char *detail)
{
	rw_jb_diag_push_ring(rw_jb_diag2_ring, &rw_jb_diag2_count, &rw_jb_diag2_total,
	    'N', 'X', detail);
}

static void
rw_jb_diag_push_port(char verdict, uint16_t port)
{
	char pbuf[12];
	char rev[6];
	size_t n = 0u;
	uint16_t v = port;
	do {
		rev[n++] = (char)('0' + (v % 10u));
		v = (uint16_t)(v / 10u);
	} while (v != 0u && n < sizeof(rev));
	pbuf[0] = 'l';
	pbuf[1] = 'o';
	pbuf[2] = ':';
	size_t o = 3u;
	while (n > 0u) {
		pbuf[o++] = rev[--n];
	}
	pbuf[o] = '\0';
	rw_jb_diag_push('C', verdict, pbuf);
}

void
rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind)
{
	if (!rw_jb_diag_proc_matches(p) || path == NULL) {
		return;
	}
	/* kind: 1 = hidden (NH -> Ring A), 2 = existed on disk (NE -> Ring A), 0 = missing (NX -> Ring B) */
	if (kind == 1) {
		rw_jb_diag_push('N', 'H', path);
		return;
	}
	if (rw_msbx_jb_diag_path_is_noise(path)) {
		return;
	}
	if (kind == 2) {
		rw_jb_diag_push('N', 'E', path);
	} else if (!rw_msbx_is_jb_hidden_path(path)) {
		rw_jb_diag_push_miss(path);
	}
}

void
rw_minimac_jb_diag_csops(proc_t p, uint32_t ops, uint32_t flags)
{
	if (!rw_jb_diag_proc_matches(p)) {
		return;
	}
	static const char hex[] = "0123456789abcdef";
	char buf[24];
	size_t o = 0u;
	buf[o++] = 'o';
	buf[o++] = 'p';
	buf[o++] = hex[(ops >> 4) & 0xfu];
	buf[o++] = hex[ops & 0xfu];
	buf[o++] = ':';
	for (int sh = 28; sh >= 0; sh -= 4) {
		buf[o++] = hex[(flags >> (unsigned int)sh) & 0xfu];
	}
	buf[o] = '\0';
	rw_jb_diag_push('C', 'S', buf);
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
	bool diag = (p != PROC_NULL && rw_jb_diag_proc_matches(p));
	if (hakios_hide_jb_apps == 0u || p == PROC_NULL ||
	    !rw_msbx_is_hidden_mount_entry(mnton, mntfrom, fstype)) {
		if (diag && mnton != NULL) {
			rw_jb_diag_push('M', 'P', mnton);
		}
		return false;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (csproc_get_validation_category(p, &valcat) != 0) {
		if (diag && mnton != NULL) {
			rw_jb_diag_push('M', 'P', mnton);
		}
		return false;
	}
	bool hide = rw_msbx_should_hide_mount(&minisandbox_state,
	    (uint32_t)valcat, mnton, mntfrom, fstype, hakios_hide_jb_apps);
	if (diag && mnton != NULL) {
		rw_jb_diag_push('M', hide ? 'H' : 'P', mnton);
	}
	return hide;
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
		if (rw_jb_diag_proc_matches(p)) {
			rw_jb_diag_push('A', 'P', "constraint_0x66");
		}
		return miniamfi_match_constraint(arg);
	}
	if (call == AMFI_SYSCALL_QUERY_BOOTARG_STATE) {
		if (rw_jb_diag_proc_matches(p)) {
			rw_jb_diag_push('A', state == 0ULL ? '0' : 'P', "query_bootarg_0x60");
		}
		return copyout(&state, arg, sizeof(state));
	}
	if (call != AMFI_SYSCALL_CHECK_DYLD_POLICY) {
		if (rw_jb_diag_proc_matches(p)) {
			rw_jb_diag_push('A', 'U', "other_amfi_call");
		}
		return ENOPOLICY;
	}
	if (rw_jb_diag_proc_matches(p)) {
		rw_jb_diag_push('A', flags == 0x001ULL ? '1' : 'P', "dyld_policy_0x5a");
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
	proc_t target;
	int error;
	bool is_self = false;
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;

	error = copyin(arg, &args, sizeof(args));
	if (error) {
		return error;
	}
	if (args.operation == 0 && !args.result) {
		return EFAULT;
	}
	if (args.operation != 0 && (!args.result || args.pid <= 0 || args.pid > INT_MAX)) {
		return 0;
	}
	if (args.pid <= 0 || args.pid > INT_MAX) {
		return ESRCH;
	}
	target = proc_find((pid_t)args.pid);
	if (target == PROC_NULL) {
		return args.operation == 0 ? ESRCH : 0;
	}
	if ((args.flags & SANDBOX_CHECK_PIDVERSION_FLAG) != 0 &&
	    (uint64_t)proc_pidversion(target) != args.pidversion) {
		proc_rele(target);
		return args.operation == 0 ? ESRCH : 0;
	}
	is_self = (target == current_proc());
	if (hakios_hide_jb_apps != 0u) {
		(void)csproc_get_validation_category(target, &valcat);
	}
	if (args.operation == 0) {
		bool sandboxed_label = minisandbox_proc_is_sandboxed(target);
		proc_rele(target);
		bool deny = sandboxed_label ||
		    rw_msbx_sandbox_check_should_deny((uint32_t)valcat, NULL, is_self, hakios_hide_jb_apps);
		if (rw_jb_diag_proc_matches(current_proc())) {
			rw_jb_diag_push('B', deny ? '1' : '0', "NULL");
		}
		uint64_t sandboxed = deny ? 1ULL : 0ULL;
		return copyout(&sandboxed, args.result, sizeof(sandboxed));
	}
	proc_rele(target);
	if (valcat == CS_VALIDATION_CATEGORY_APP_STORE && hakios_hide_jb_apps != 0u) {
		char opbuf[32];
		const char *op_str = NULL;
		size_t oplen = 0;
		opbuf[0] = '\0';
		if (copyinstr(args.operation, opbuf, sizeof(opbuf), &oplen) == 0) {
			op_str = opbuf;
		}
		bool deny = (op_str != NULL &&
		    rw_msbx_sandbox_check_should_deny((uint32_t)valcat, op_str, is_self, hakios_hide_jb_apps));
		if (rw_jb_diag_proc_matches(current_proc())) {
			rw_jb_diag_push('B', deny ? '1' : '0', op_str != NULL ? op_str : "?");
		}
		if (deny) {
			const uint64_t denied = 1ULL;
			(void)copyout(&denied, args.result, sizeof(denied));
		}
	}
	return 0;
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

static int
minisandbox_policy_syscall(struct proc *p, int call, user_addr_t arg)
{
	if (rw_msbx_record_syscall_first_seen(&minisandbox_state, call, minisandbox_log_verbose)) {
		printf("minisandbox: request %d (first seen from %s[%d]): %s\n", call, p->p_comm, proc_getpid(p),
		    call == SANDBOX_SYSCALL_CHECK ||
		    (call >= SANDBOX_SYSCALL_CONTAINER_PATH && call <= SANDBOX_SYSCALL_EXTENSION_RELEASE) ? "answered" : "allowed");
	}
	if (call == SANDBOX_SYSCALL_CHECK) {
		return minisandbox_check(arg);
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_ISSUE) {
		int err = minisandbox_extension_issue(p, arg);
		(void)rw_msbx_record_sb_op(&minisandbox_state, true, err, 0u);
		return err;
	}
	if (call == SANDBOX_SYSCALL_EXTENSION_CONSUME) {
		int err = minisandbox_extension_consume(p, arg);
		(void)rw_msbx_record_sb_op(&minisandbox_state, false, err, 0u);
		return err;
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
	proc_t proc = current_proc();

	if (priv == PRIV_WORK_INTERVAL) {
		return 0;
	}
	if (priv == PRIV_GLOBAL_PROC_INFO && hakios_hide_jb_apps != 0u && proc != PROC_NULL) {
		unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
		if (csproc_get_validation_category(proc, &valcat) == 0 &&
		    rw_msbx_should_deny_app_global_proc_info(&minisandbox_state,
		    (uint32_t)valcat, hakios_hide_jb_apps)) {
			if (rw_jb_diag_proc_matches(proc)) {
				rw_jb_diag_push('P', 'D', "PRIV_GLOBAL_PROC_INFO");
			}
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
	if (rw_msbx_record_priv_refused(&minisandbox_state, (int32_t)priv)) {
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
	if (namestring == NULL || newctl != 0 || newlen != 0) {
		return 0;
	}
	proc_t proc = current_proc();
	bool diag = (proc != PROC_NULL && rw_jb_diag_proc_matches(proc) &&
	    !rw_msbx_jb_diag_sysctl_is_noise(namestring));
	if (namestring[0] != 'k') {
		if (diag) {
			rw_jb_diag_push('S', 'P', namestring);
		}
		return 0;
	}
	bool is_bootargs = (strcmp(namestring, RW_MSBX_BOOTARGS_SYSCTL) == 0);
	bool is_cand = is_bootargs ||
	    strcmp(namestring, RW_MSBX_EXEC_INJECT_SYSCTL) == 0 ||
	    strncmp(namestring, "kern.proc.", 10u) == 0;
	if (!is_cand) {
		if (diag) {
			rw_jb_diag_push('S', 'P', namestring);
		}
		return 0;
	}
	if (proc == PROC_NULL) {
		return 0;
	}
	if (is_bootargs && minisandbox_log_verbose == 0u &&
	    rw_msbx_should_deny_bootargs_sysctl(&minisandbox_state, namestring,
	    false, proc->p_comm, proc->p_name, minisandbox_log_verbose)) {
		return EPERM;
	}
	if (hakios_hide_jb_apps != 0u) {
		unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
		if (csproc_get_validation_category(proc, &valcat) == 0 &&
		    rw_msbx_should_deny_app_sysctl(&minisandbox_state, (uint32_t)valcat,
		    namestring, false, hakios_hide_jb_apps)) {
			if (diag) {
				rw_jb_diag_push('S', 'D', namestring);
			}
			return EPERM;
		}
	}
	if (diag) {
		rw_jb_diag_push('S', 'P', namestring);
	}
	return 0;
}

static int
minisandbox_vnode_check_open(__unused kauth_cred_t cred, struct vnode *vp,
    __unused struct label *label, int acc_mode)
{
	if (vp == NULL) {
		return 0;
	}
	if ((acc_mode & FWRITE) == 0) {
		if (vp->v_type == VDIR && hakios_hide_jb_apps != 0u) {
			proc_t proc = current_proc();
			unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
			if (proc != PROC_NULL &&
			    csproc_get_validation_category(proc, &valcat) == 0 &&
			    valcat == CS_VALIDATION_CATEGORY_APP_STORE) {
				char pathbuf[256];
				int pathlen = (int)sizeof(pathbuf);
				if (vn_getpath(vp, pathbuf, &pathlen) == 0) {
					bool deny = rw_msbx_should_deny_app_dir_read(&minisandbox_state,
					    (uint32_t)valcat, pathbuf, hakios_hide_jb_apps);
					if (rw_jb_diag_proc_matches(proc) &&
					    (deny || !rw_msbx_jb_diag_path_is_noise(pathbuf))) {
						rw_jb_diag_push('O', deny ? 'D' : 'P', pathbuf);
					}
					if (deny) {
						return EPERM;
					}
				}
			}
		}
		return 0;
	}
	if (vp->v_type == VCHR) {
		uint32_t rdev = (uint32_t)vnode_specrdev(vp);
		if (rdev != RW_MSBX_CONSOLE_RDEV) {
			return 0;
		}
		proc_t proc = current_proc();
		if (proc == PROC_NULL) {
			return 0;
		}
		if (rw_msbx_should_deny_console_open(&minisandbox_state, true, rdev, acc_mode,
		    proc->p_comm, proc->p_name, minisandbox_log_verbose)) {
			return EPERM;
		}
		return 0;
	}
	if (vp->v_type == VREG && hakios_hide_jb_apps != 0u) {
		proc_t proc = current_proc();
		unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
		if (proc == PROC_NULL ||
		    csproc_get_validation_category(proc, &valcat) != 0 ||
		    valcat != CS_VALIDATION_CATEGORY_APP_STORE) {
			return 0;
		}
		char pathbuf[384];
		int pathlen = (int)sizeof(pathbuf);
		if (vn_getpath(vp, pathbuf, &pathlen) == 0) {
			bool deny = rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
			    pathbuf, false, hakios_hide_jb_apps);
			if (rw_jb_diag_proc_matches(proc) && (deny || !rw_msbx_jb_diag_path_is_noise(pathbuf))) {
				rw_jb_diag_push('W', deny ? 'D' : 'P', pathbuf);
			}
			if (deny) {
				return EPERM;
			}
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
	if (vn_getpath(dvp, pathbuf, &pathlen) == 0) {
		bool deny = rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
		    pathbuf, true, hakios_hide_jb_apps);
		if (rw_jb_diag_proc_matches(proc) && (deny || !rw_msbx_jb_diag_path_is_noise(pathbuf))) {
			rw_jb_diag_push('K', deny ? 'D' : 'P', pathbuf);
		}
		if (deny) {
			return EPERM;
		}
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
	if (vn_getpath(vp, pathbuf, &pathlen) == 0) {
		bool deny = rw_msbx_should_deny_app_write(&minisandbox_state, (uint32_t)valcat,
		    pathbuf, false, hakios_hide_jb_apps);
		if (rw_jb_diag_proc_matches(proc) && (deny || !rw_msbx_jb_diag_path_is_noise(pathbuf))) {
			rw_jb_diag_push('X', deny ? 'D' : 'P', pathbuf);
		}
		if (deny) {
			return EACCES;
		}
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
	if (vn_getpath(dvp, pathbuf, &pathlen) == 0) {
		bool deny = rw_msbx_should_deny_app_readdir(&minisandbox_state, (uint32_t)valcat,
		    pathbuf, hakios_hide_jb_apps);
		if (rw_jb_diag_proc_matches(proc) && (deny || !rw_msbx_jb_diag_path_is_noise(pathbuf))) {
			rw_jb_diag_push('R', deny ? 'D' : 'P', pathbuf);
		}
		if (deny) {
			return EPERM;
		}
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
		if (rw_jb_diag_proc_matches(proc)) {
			rw_jb_diag_push('F', 'D', "fork");
		}
		return EPERM;
	}
	return 0;
}

static int
minisandbox_socket_check_connect(__unused kauth_cred_t cred, __unused socket_t so,
    __unused struct label *socklabel, struct sockaddr *addr)
{
	if (hakios_hide_jb_apps == 0u || addr == NULL) {
		return 0;
	}
	uint32_t fam = (uint32_t)addr->sa_family;
	uint16_t port = 0u;
	uint32_t ipv4 = 0u;
	uint8_t ipv6_buf[16];
	const uint8_t *ipv6 = NULL;
	bool is_lo = false;
	if (fam == AF_INET) {
		if (addr->sa_len < sizeof(struct sockaddr_in)) {
			return 0;
		}
		struct sockaddr_in sin;
		memcpy(&sin, addr, sizeof(sin));
		port = ntohs(sin.sin_port);
		ipv4 = ntohl(sin.sin_addr.s_addr);
		is_lo = rw_msbx_is_loopback_ipv4(ipv4);
	} else if (fam == AF_INET6) {
		if (addr->sa_len < sizeof(struct sockaddr_in6)) {
			return 0;
		}
		struct sockaddr_in6 sin6;
		memcpy(&sin6, addr, sizeof(sin6));
		port = ntohs(sin6.sin6_port);
		memcpy(ipv6_buf, &sin6.sin6_addr, sizeof(ipv6_buf));
		ipv6 = ipv6_buf;
		is_lo = rw_msbx_is_loopback_ipv6(ipv6);
	} else {
		return 0;
	}
	if (!is_lo) {
		return 0;
	}
	proc_t proc = current_proc();
	bool diag = (proc != PROC_NULL && rw_jb_diag_proc_matches(proc));
	if (!rw_msbx_is_jb_probe_port(port)) {
		if (diag) {
			rw_jb_diag_push_port('P', port);
		}
		return 0;
	}
	unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
	if (proc == PROC_NULL || csproc_get_validation_category(proc, &valcat) != 0) {
		return 0;
	}
	if (rw_msbx_should_deny_app_connect(&minisandbox_state, (uint32_t)valcat,
	    fam, port, ipv4, ipv6, hakios_hide_jb_apps)) {
		if (diag) {
			rw_jb_diag_push_port('D', port);
		}
		return ECONNREFUSED;
	}
	return 0;
}

static int
minisandbox_iokit_check_filter_properties(__unused kauth_cred_t cred,
    __unused io_object_t entry)
{
	proc_t proc = current_proc();
	if (proc == PROC_NULL) {
		return 0;
	}
	if (rw_jb_diag_proc_matches(proc)) {
		return 1;
	}
	if (hakios_hide_jb_apps != 0u && rw_minimac_is_app_store_hidden(proc)) {
		return 1;
	}
	return 0;
}

static int
minisandbox_iokit_check_get_property(__unused kauth_cred_t cred,
    __unused io_object_t entry, const char *name)
{
	if (name == NULL || name[0] == '\0') {
		return 0;
	}
	proc_t proc = current_proc();
	if (proc == PROC_NULL) {
		return 0;
	}
	bool diag = rw_jb_diag_proc_matches(proc) && rw_msbx_iokit_prop_is_diag_interesting(name);
	bool deny = false;
	if (hakios_hide_jb_apps != 0u && rw_msbx_is_hidden_iokit_prop(name)) {
		unsigned int valcat = CS_VALIDATION_CATEGORY_INVALID;
		if (csproc_get_validation_category(proc, &valcat) == 0 &&
		    rw_msbx_should_deny_iokit_prop(&minisandbox_state, (uint32_t)valcat,
		    name, hakios_hide_jb_apps)) {
			deny = true;
		}
	}
	if (diag) {
		rw_jb_diag_push('I', deny ? 'D' : 'P', name);
	}
	return deny ? EPERM : 0;
}

static int
nx789j_minimac_stats_sysctl SYSCTL_HANDLER_ARGS
{
	(void)oidp;
	(void)arg1;
	(void)arg2;
	char line[448];
	uint64_t deny = __atomic_load_n(&minisandbox_state.img4ConsoleDenied, __ATOMIC_RELAXED);
	uint64_t ba_deny = __atomic_load_n(&minisandbox_state.img4BootargsDenied, __ATOMIC_RELAXED);
	uint64_t app_no_plat = __atomic_load_n(&minisandbox_state.appNoPlatformCount, __ATOMIC_RELAXED);
	uint64_t app_valcat = __atomic_load_n(&minisandbox_state.appValCatCount, __ATOMIC_RELAXED);
	uint64_t teamid_synth = __atomic_load_n(&minisandbox_state.teamidSynthCount, __ATOMIC_RELAXED);
	uint64_t jb_hide = __atomic_load_n(&minisandbox_state.jbHideCount, __ATOMIC_RELAXED);
	uint64_t jb_fork = __atomic_load_n(&minisandbox_state.jbForkDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_wr = __atomic_load_n(&minisandbox_state.jbWriteDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_port = __atomic_load_n(&minisandbox_state.jbPortDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_sysctl = __atomic_load_n(&minisandbox_state.jbSysctlDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_rd = __atomic_load_n(&minisandbox_state.jbReaddirDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_mnt = __atomic_load_n(&minisandbox_state.jbMountHideCount, __ATOMIC_RELAXED);
	uint64_t jb_pi = __atomic_load_n(&minisandbox_state.jbProcInfoDenyCount, __ATOMIC_RELAXED);
	uint64_t jb_amfi = __atomic_load_n(&minisandbox_state.jbAmfiParityCount, __ATOMIC_RELAXED);
	uint64_t jb_iokit = __atomic_load_n(&minisandbox_state.jbIokitDenyCount, __ATOMIC_RELAXED);
	uint64_t iss_ok = __atomic_load_n(&minisandbox_state.sbIssueOk, __ATOMIC_RELAXED);
	uint64_t con_ok = __atomic_load_n(&minisandbox_state.sbConsumeOk, __ATOMIC_RELAXED);
	uint64_t sb_err = __atomic_load_n(&minisandbox_state.sbErrCount, __ATOMIC_RELAXED);
	uint64_t mask = __atomic_load_n(&minisandbox_state.seenSyscallMask, __ATOMIC_RELAXED);
	uint32_t pdeny = __atomic_load_n(&minisandbox_state.privSeenCount, __ATOMIC_RELAXED);
	int n = snprintf(line, sizeof(line),
	    "sb_ext=1 log=%u img4_cons_deny=%llu sb_ok=%llu/%llu sb_err=%llu req_mask=0x%llx priv_deny=%u img4_ba_deny=%llu app_no_plat=%llu app_valcat=%llu teamid_synth=%llu jb_hide=%llu jb_fork=%llu jb_wr=%llu jb_port=%llu jb_sysctl=%llu jb_rd=%llu jb_mnt=%llu jb_pi=%llu jb_amfi=%llu jb_iokit=%llu",
	    minisandbox_log_verbose != 0u ? 1u : 0u,
	    (unsigned long long)deny,
	    (unsigned long long)iss_ok,
	    (unsigned long long)con_ok,
	    (unsigned long long)sb_err,
	    (unsigned long long)mask,
	    (unsigned int)pdeny,
	    (unsigned long long)ba_deny,
	    (unsigned long long)app_no_plat,
	    (unsigned long long)app_valcat,
	    (unsigned long long)teamid_synth,
	    (unsigned long long)jb_hide,
	    (unsigned long long)jb_fork,
	    (unsigned long long)jb_wr,
	    (unsigned long long)jb_port,
	    (unsigned long long)jb_sysctl,
	    (unsigned long long)jb_rd,
	    (unsigned long long)jb_mnt,
	    (unsigned long long)jb_pi,
	    (unsigned long long)jb_amfi,
	    (unsigned long long)jb_iokit);
	if (n < 0) {
		return EINVAL;
	}
	size_t outlen = ((size_t)n < sizeof(line)) ? (size_t)n + 1u : sizeof(line);
	return SYSCTL_OUT(req, line, outlen);
}

static SYSCTL_PROC(_hw, OID_AUTO, nx789j_minimac_stats,
    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED,
    NULL, 0, nx789j_minimac_stats_sysctl, "A",
    "NX789J minimac/minisandbox non-PII policy telemetry");

static int
nx789j_jb_diag_comm_sysctl SYSCTL_HANDLER_ARGS
{
	(void)oidp;
	(void)arg1;
	(void)arg2;
	char cur[32];
	memcpy(cur, rw_jb_diag_comm, sizeof(cur));
	cur[sizeof(cur) - 1u] = '\0';
	int err = sysctl_handle_string(oidp, cur, sizeof(cur), req);
	if (err == 0 && req->newptr != USER_ADDR_NULL) {
		__atomic_store_n(&rw_jb_diag_enabled, 0u, __ATOMIC_RELEASE);
		memset(rw_jb_diag_ring, 0, sizeof(rw_jb_diag_ring));
		__atomic_store_n(&rw_jb_diag_count, 0u, __ATOMIC_RELEASE);
		__atomic_store_n(&rw_jb_diag_total, 0u, __ATOMIC_RELEASE);
		memset(rw_jb_diag2_ring, 0, sizeof(rw_jb_diag2_ring));
		__atomic_store_n(&rw_jb_diag2_count, 0u, __ATOMIC_RELEASE);
		__atomic_store_n(&rw_jb_diag2_total, 0u, __ATOMIC_RELEASE);
		size_t n = strnlen(cur, sizeof(cur) - 1u);
		while (n > 0u && (cur[n - 1u] == '\n' || cur[n - 1u] == '\r' || cur[n - 1u] == ' ')) {
			cur[--n] = '\0';
		}
		if (n == 1u && cur[0] == '0') {
			cur[0] = '\0';
			n = 0u;
		}
		memcpy(rw_jb_diag_comm, cur, sizeof(rw_jb_diag_comm));
		if (n > 0u) {
			__atomic_store_n(&rw_jb_diag_enabled, 1u, __ATOMIC_RELEASE);
		}
	}
	return err;
}

static int
nx789j_jb_diag_fmt_ring(struct sysctl_req *req, const char *label,
    char ring[RW_JB_DIAG_SLOTS][RW_JB_DIAG_ENTRY_LEN],
    uint32_t *cntp, uint32_t *totp)
{
	char out[1980];
	uint32_t cnt = __atomic_load_n(cntp, __ATOMIC_ACQUIRE);
	uint32_t tot = __atomic_load_n(totp, __ATOMIC_RELAXED);
	uint32_t shown = (cnt < RW_JB_DIAG_SLOTS) ? cnt : RW_JB_DIAG_SLOTS;
	int pos = snprintf(out, sizeof(out), "%s comm=%s uniq=%u tot=%u\n",
	    label,
	    rw_jb_diag_comm[0] != '\0' ? rw_jb_diag_comm : "<off>",
	    (unsigned int)cnt, (unsigned int)tot);
	if (pos < 0) {
		return EINVAL;
	}
	for (uint32_t i = 0u; i < shown && (size_t)pos + 4u < sizeof(out); i++) {
		int w = snprintf(out + pos, sizeof(out) - (size_t)pos, "%s\n", ring[i]);
		if (w <= 0) {
			break;
		}
		if ((size_t)pos + (size_t)w >= sizeof(out)) {
			pos = (int)sizeof(out) - 1;
			break;
		}
		pos += w;
	}
	return SYSCTL_OUT(req, out, (size_t)pos + 1u);
}

static int
nx789j_jb_diag_log_sysctl SYSCTL_HANDLER_ARGS
{
	(void)oidp;
	(void)arg1;
	(void)arg2;
	return nx789j_jb_diag_fmt_ring(req, "ringA", rw_jb_diag_ring,
	    &rw_jb_diag_count, &rw_jb_diag_total);
}

static int
nx789j_jb_diag_log2_sysctl SYSCTL_HANDLER_ARGS
{
	(void)oidp;
	(void)arg1;
	(void)arg2;
	return nx789j_jb_diag_fmt_ring(req, "ringB", rw_jb_diag2_ring,
	    &rw_jb_diag2_count, &rw_jb_diag2_total);
}

static SYSCTL_PROC(_hw, OID_AUTO, nx789j_jb_diag_comm,
    CTLTYPE_STRING | CTLFLAG_RW | CTLFLAG_LOCKED,
    NULL, 0, nx789j_jb_diag_comm_sysctl, "A",
    "NX789J opt-in per-process jailbreak probe audit target comm (root-only)");

static SYSCTL_PROC(_hw, OID_AUTO, nx789j_jb_diag_log,
    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED,
    NULL, 0, nx789j_jb_diag_log_sysctl, "A",
    "NX789J opt-in deduplicated high-signal jailbreak probe audit ring A");

static SYSCTL_PROC(_hw, OID_AUTO, nx789j_jb_diag_log2,
    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED,
    NULL, 0, nx789j_jb_diag_log2_sysctl, "A",
    "NX789J opt-in deduplicated missing-path probe audit ring B");

static const struct mac_policy_ops minisandbox_ops = {
	.mpo_policy_syscall = minisandbox_policy_syscall,
	.mpo_system_check_sysctlbyname = minisandbox_system_check_sysctlbyname,
	.mpo_priv_grant = minisandbox_priv_grant,
	.mpo_proc_check_fork = minisandbox_proc_check_fork,
	.mpo_socket_check_connect = minisandbox_socket_check_connect,
	.mpo_vnode_check_open = minisandbox_vnode_check_open,
	.mpo_vnode_check_create = minisandbox_vnode_check_create,
	.mpo_vnode_check_access = minisandbox_vnode_check_access,
	.mpo_vnode_check_readdir = minisandbox_vnode_check_readdir,
	.mpo_iokit_check_filter_properties = minisandbox_iokit_check_filter_properties,
	.mpo_iokit_check_get_property = minisandbox_iokit_check_get_property,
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
