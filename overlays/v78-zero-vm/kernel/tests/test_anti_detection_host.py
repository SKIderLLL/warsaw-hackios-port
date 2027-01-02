#!/usr/bin/env python3
"""Host verification suite for warsaw-port v78 anti-detection parity.

Covers:
  1. Static hygiene on MiniSandboxPolicyCore.h (consistent line endings, pure integer /
     zero FP ops, lock-free atomics, literal lengths in strncmp/path helpers, no unintended
     hiding of /annibale/lib or /redwood/lib).
  2. Dual-compiler (clang & gcc) C11 host test (-Wall -Wextra -Werror, ASan+UBSan and
     TSan when available; uses WSL automatically on Windows when native compilers are
     absent) exercising:
       - TrollStore / LaunchDaemons / /var/jb / /annibale/bin hiding for APP_STORE vs
         PLATFORM/INVALID/kill-switch
       - Preservation of /annibale/lib, /redwood/lib, /private/var/containers/Bundle/...
       - com.annibale. leaf name hiding vs RedwoodMetal / com.redwood.turnip-cache /
         org.unixnu.metal preservation
       - Loopback IPv4 (127.0.0.1, 0.0.0.0) & IPv6 (::1, ::, ::ffff:127.0.0.1) probe
         ports {22, 44, 2222, 6969, 8099, 19836, 27042} vs non-loopback & {80, 443, 7890}
       - rw_msbx_sandbox_check_should_deny() full matrix
       - rw_msbx_should_deny_iokit_prop() full matrix
       - Mount hiding, app dir/readdir/write, and jb_diag noise filtering sanity
       - 6-thread x 10,000-op race & exact atomic counter sanity (pthreads)
  3. Static verification of kern_minimac.c (warsaw-port symbols preserved, all new MAC
     hooks / jb_diag / minimac_stats wired, lock-free hot paths, syntax/unused-static
     hygiene).
  4. Static + synthetic-fixture idempotency verification of apply_kernel_v78.py
     (py_compile, required markers, systemcalls.c NOT patched, fresh apply + upgrade +
     idempotent re-run on minimal XNU-12377 fixtures).
"""
from __future__ import annotations

import importlib.util
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

KERNEL_DIR = Path(__file__).resolve().parents[1]
POLICY_H = KERNEL_DIR / "added/bsd/kern/MiniSandboxPolicyCore.h"
MINIMAC_C = KERNEL_DIR / "added/bsd/kern/kern_minimac.c"
PATCHER_PY = KERNEL_DIR / "apply_kernel_v78.py"

C_HOST_TEST = r'''
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "MiniSandboxPolicyCore.h"

static int g_pass = 0;
static int g_fail = 0;

#define CHECK(cond, msg) do { \
	if (cond) { \
		g_pass++; \
	} else { \
		g_fail++; \
		fprintf(stderr, "FAIL: %s (line %d)\n", (msg), __LINE__); \
	} \
} while (0)

struct WorkerArg {
	struct RwMiniSandboxState *st;
	uint32_t tid;
	uint32_t unknownLogged;
	uint32_t privLogged;
	uint32_t errLogged;
};

static void *
race_worker(void *arg)
{
	struct WorkerArg *w = (struct WorkerArg *)arg;
	struct RwMiniSandboxState *st = w->st;
	const int knownCalls[] = { 1, 2, 4, 5, 6, 7, 12, 15, 16, 22, 28 };
	const int unknownCalls[] = { 9, 17, 33, 45, 63 };
	const uint16_t probePorts[] = { 22u, 44u, 2222u, 6969u, 8099u, 19836u, 27042u };
	const uint8_t ip6_v4lo[16] = { 0,0,0,0,0,0,0,0,0,0,0xff,0xff,127,0,0,1 };

	for (uint32_t i = 0u; i < 10000u; i++) {
		assert(rw_msbx_should_hide_jb_path(st, RW_MSBX_VALCAT_APP_STORE,
		    "/Applications/TrollStore.app", 1u));
		assert(rw_msbx_should_hide_jb_path(st, RW_MSBX_VALCAT_APP_STORE,
		    "/System/Library/LaunchDaemons/com.annibale.trollstore.plist", 1u));
		assert(!rw_msbx_should_hide_jb_path(st, RW_MSBX_VALCAT_APP_STORE,
		    "/annibale/lib/libredwood26_store.dylib", 1u));
		assert(!rw_msbx_should_hide_jb_path(st, RW_MSBX_VALCAT_APP_STORE,
		    "/redwood/lib/RedwoodMetal.bundle", 1u));

		uint16_t port = probePorts[(i + w->tid) % 7u];
		assert(rw_msbx_should_deny_app_connect(st, RW_MSBX_VALCAT_APP_STORE,
		    RW_MSBX_AF_INET, port, 0x7f000001u, NULL, 1u));
		assert(rw_msbx_should_deny_app_connect(st, RW_MSBX_VALCAT_APP_STORE,
		    RW_MSBX_AF_INET6, port, 0u, ip6_v4lo, 1u));
		assert(!rw_msbx_should_deny_app_connect(st, RW_MSBX_VALCAT_APP_STORE,
		    RW_MSBX_AF_INET, 443u, 0x7f000001u, NULL, 1u));

		assert(rw_msbx_should_deny_iokit_prop(st, RW_MSBX_VALCAT_APP_STORE,
		    "debug-enabled", 1u));
		assert(!rw_msbx_should_deny_iokit_prop(st, RW_MSBX_VALCAT_APP_STORE,
		    "model", 1u));
		assert(rw_msbx_should_deny_app_fork(st, RW_MSBX_VALCAT_APP_STORE, 1u));
		assert(rw_msbx_should_deny_app_sysctl(st, RW_MSBX_VALCAT_APP_STORE,
		    "kern.bootargs", false, 1u));
		assert(rw_msbx_should_deny_app_readdir(st, RW_MSBX_VALCAT_APP_STORE,
		    "/Applications", 1u));
		assert(rw_msbx_should_hide_mount(st, RW_MSBX_VALCAT_APP_STORE,
		    "/annibale", "root_device", "apfs", 1u));
		assert(rw_msbx_should_deny_console_open(st, true, 0u, RW_MSBX_FWRITE,
		    "mobileassetd", "mobileassetd", 0u));
		assert(rw_msbx_should_deny_bootargs_sysctl(st, "kern.bootargs", false,
		    "mobileassetd", "mobileassetd", 0u));

		assert(!rw_msbx_record_sb_op(st, (i & 1u) == 0u, 0, 0u));
		if ((i % 2500u) == 0u && rw_msbx_record_sb_op(st, true, 14, 0u)) {
			w->errLogged++;
		}
		int kc = knownCalls[(i + w->tid) % 11u];
		assert(!rw_msbx_record_syscall_first_seen(st, kc, 0u));
		int uc = unknownCalls[(i + w->tid) % 5u];
		if (rw_msbx_record_syscall_first_seen(st, uc, 0u)) {
			w->unknownLogged++;
		}
		int32_t priv = (int32_t)(1000u + ((i + w->tid * 7u) % 40u));
		if (rw_msbx_record_priv_refused(st, priv)) {
			w->privLogged++;
		}
	}
	return NULL;
}

int
main(void)
{
	/* T1: Hidden paths (APP_STORE hidden; PLATFORM/INVALID/kill-switch allowed) */
	{
		struct RwMiniSandboxState st;
		rw_msbx_state_init(&st);

		const char *mustHide[] = {
			"/Applications/TrollStore.app",
			"/Applications/TrollStore.app/",
			"/Applications/TrollStore.app/TrollStore",
			"//Applications/TrollStore.app/Info.plist",
			"/Applications/TrollStorePersistenceHelper.app",
			"/Applications/TrollStorePersistenceHelper.app/TrollStorePersistenceHelper",
			"/System/Library/LaunchDaemons/com.annibale.trollstore.plist",
			"/System/Library/LaunchDaemons/com.annibale.sshd.plist",
			"/System/Library/LaunchDaemons/com.redwood.sshd.plist",
			"/var/jb",
			"/var/jb/",
			"/var/jb/usr/bin/ssh",
			"/private/var/jb",
			"/private/var/jb/Library/MobileSubstrate",
			"/jb/.procursus_strapped",
			"/annibale",
			"/annibale/",
			"/annibale/bin/trollstorehelper",
			"/annibale/etc/inject.conf",
			"/annibale/LaunchDaemons/com.annibale.trollstore.plist",
			"/redwood",
			"/redwood/bin/hotd",
			"/redwood/LaunchDaemons/com.redwood.anisetted.plist",
			"/Applications/Sileo.app",
			"/var/mobile/Library/Preferences/com.annibale.trollstore.plist",
			"/private/var/mobile/Library/Caches/com.annibale.helper/cache.db",
			"/var/mobile/Library/HTTPStorages/com.annibale.app",
		};
		const size_t nHide = sizeof(mustHide) / sizeof(mustHide[0]);
		for (size_t i = 0; i < nHide; i++) {
			CHECK(rw_msbx_is_jb_hidden_path(mustHide[i]), mustHide[i]);
			CHECK(rw_msbx_should_hide_jb_path(&st, RW_MSBX_VALCAT_APP_STORE, mustHide[i], 1u),
			    "T1 APP_STORE must hide path");
			CHECK(!rw_msbx_should_hide_jb_path(&st, RW_MSBX_VALCAT_PLATFORM, mustHide[i], 1u),
			    "T1 PLATFORM must allow path");
			CHECK(!rw_msbx_should_hide_jb_path(&st, RW_MSBX_VALCAT_INVALID, mustHide[i], 1u),
			    "T1 INVALID must allow path");
			CHECK(!rw_msbx_should_hide_jb_path(&st, RW_MSBX_VALCAT_APP_STORE, mustHide[i], 0u),
			    "T1 kill-switch must allow path");
		}
		CHECK(st.jbHideCount == nHide, "T1 exact jbHideCount");

		const char *mustAllow[] = {
			"/annibale/lib/libredwood26_store.dylib",
			"/annibale/lib/RedwoodMetal.bundle/RedwoodMetal",
			"/redwood/lib/RedwoodMetal.bundle",
			"/redwood/lib/RedwoodMetal.bundle/libvulkan_freedreno.dylib",
			"/private/var/containers/Bundle/Application/190150CB-E814-4C3B-98BA-D5E86A7F1578/WeChat.app/WeChat",
			"/var/containers/Bundle/Application/UUID/App.app/App",
			"/Applications/TrollStore2.app",
			"/Applications/TrollStorePersistenceHelper2.app",
			"/System/Library/LaunchDaemons/com.apple.SpringBoard.plist",
			"/var/jb2",
			"/private/var/hakios_fonts/PingFangUI.ttc",
			"",
			NULL,
		};
		for (size_t i = 0; i < sizeof(mustAllow) / sizeof(mustAllow[0]); i++) {
			CHECK(!rw_msbx_is_jb_hidden_path(mustAllow[i]), "T1 mustAllow is_jb_hidden_path == false");
			CHECK(!rw_msbx_should_hide_jb_path(&st, RW_MSBX_VALCAT_APP_STORE, mustAllow[i], 1u),
			    "T1 mustAllow APP_STORE visible");
		}
		CHECK(st.jbHideCount == nHide, "T1 jbHideCount unchanged on allowed paths");
	}

	/* T2: Leaf-name hiding & GPU shader cache preservation */
	{
		CHECK(rw_msbx_is_jb_leaf_name("com.annibale."), "T2 hide exact com.annibale.");
		CHECK(rw_msbx_is_jb_leaf_name("com.annibale.trollstore.plist"), "T2 hide com.annibale.trollstore.plist");
		CHECK(rw_msbx_is_jb_leaf_name("com.annibale.helper"), "T2 hide com.annibale.helper");
		CHECK(rw_msbx_is_jb_leaf_name("org.coolstar.SileoStore"), "T2 hide org.coolstar.SileoStore");
		CHECK(rw_msbx_is_jb_leaf_name("com.opa334.TrollStoreLite.plist"), "T2 hide com.opa334.TrollStoreLite.plist");
		CHECK(rw_msbx_is_jb_leaf_name("com.redwood.anisetted"), "T2 hide com.redwood.anisetted");

		CHECK(!rw_msbx_is_jb_leaf_name("RedwoodMetal"), "T2 preserve RedwoodMetal");
		CHECK(!rw_msbx_is_jb_leaf_name("RedwoodMetal/cache.bin"), "T2 preserve RedwoodMetal subpath");
		CHECK(!rw_msbx_is_jb_leaf_name("com.redwood.turnip-cache"), "T2 preserve com.redwood.turnip-cache");
		CHECK(!rw_msbx_is_jb_leaf_name("com.redwood.turnip-cache/vk.bin"), "T2 preserve turnip-cache subpath");
		CHECK(!rw_msbx_is_jb_leaf_name("org.unixnu.metal"), "T2 preserve org.unixnu.metal");
		CHECK(!rw_msbx_is_jb_leaf_name("org.unixnu.metal/shader.bin"), "T2 preserve org.unixnu.metal subpath");
		CHECK(!rw_msbx_is_jb_leaf_name("com.apple.UIKit.plist"), "T2 preserve Apple plist");
		CHECK(!rw_msbx_is_jb_leaf_name("com.annibale"), "T2 no-dot com.annibale not matched");
		CHECK(!rw_msbx_is_jb_leaf_name(""), "T2 empty safe");
		CHECK(!rw_msbx_is_jb_leaf_name(NULL), "T2 NULL safe");

		CHECK(!rw_msbx_is_jb_hidden_path("/private/var/mobile/Library/Caches/RedwoodMetal/cache.bin"),
		    "T2 full path preserve RedwoodMetal");
		CHECK(!rw_msbx_is_jb_hidden_path("/var/mobile/Library/Caches/com.redwood.turnip-cache/vk.bin"),
		    "T2 full path preserve com.redwood.turnip-cache");
		CHECK(!rw_msbx_is_jb_hidden_path("/var/mobile/Library/Caches/org.unixnu.metal/m.bin"),
		    "T2 full path preserve org.unixnu.metal");
	}

	/* T3: Loopback IPv4 & IPv6 TCP probe port matrix */
	{
		struct RwMiniSandboxState st;
		rw_msbx_state_init(&st);

		const uint16_t denyPorts[] = { 22u, 44u, 2222u, 6969u, 8099u, 19836u, 27042u };
		const uint16_t allowPorts[] = { 80u, 443u, 7890u, 1080u, 8080u, 19835u, 19837u };
		const uint32_t lo4[] = { 0x7f000001u, 0x00000000u, 0x7f000002u };
		const uint8_t ip6_lo[16]     = { 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1 };
		const uint8_t ip6_any[16]    = { 0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0 };
		const uint8_t ip6_v4lo[16]   = { 0,0,0,0,0,0,0,0,0,0,0xff,0xff,127,0,0,1 };
		const uint8_t ip6_v4any[16]  = { 0,0,0,0,0,0,0,0,0,0,0xff,0xff,0,0,0,0 };
		const uint8_t ip6_pub[16]    = { 0x24,0x08,0,0,0,0,0,0,0,0,0,0,0,0,0,1 };
		const uint8_t ip6_v4pub[16]  = { 0,0,0,0,0,0,0,0,0,0,0xff,0xff,1,1,1,1 };
		const uint8_t *lo6[] = { ip6_lo, ip6_any, ip6_v4lo, ip6_v4any };

		uint64_t expectedDenies = 0u;
		for (size_t p = 0; p < sizeof(denyPorts) / sizeof(denyPorts[0]); p++) {
			uint16_t port = denyPorts[p];
			for (size_t a = 0; a < sizeof(lo4) / sizeof(lo4[0]); a++) {
				CHECK(rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
				    RW_MSBX_AF_INET, port, lo4[a], NULL, 1u), "T3 deny IPv4 loopback probe");
				expectedDenies++;
				CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_PLATFORM,
				    RW_MSBX_AF_INET, port, lo4[a], NULL, 1u), "T3 allow IPv4 PLATFORM");
				CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_INVALID,
				    RW_MSBX_AF_INET, port, lo4[a], NULL, 1u), "T3 allow IPv4 INVALID");
				CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
				    RW_MSBX_AF_INET, port, lo4[a], NULL, 0u), "T3 allow IPv4 kill-switch");
			}
			for (size_t a = 0; a < sizeof(lo6) / sizeof(lo6[0]); a++) {
				CHECK(rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
				    RW_MSBX_AF_INET6, port, 0u, lo6[a], 1u), "T3 deny IPv6 loopback probe");
				expectedDenies++;
				CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_PLATFORM,
				    RW_MSBX_AF_INET6, port, 0u, lo6[a], 1u), "T3 allow IPv6 PLATFORM");
				CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
				    RW_MSBX_AF_INET6, port, 0u, lo6[a], 0u), "T3 allow IPv6 kill-switch");
			}
			/* Non-loopback must always be allowed */
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET, port, 0x08080808u, NULL, 1u), "T3 allow non-loopback IPv4");
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET6, port, 0u, ip6_pub, 1u), "T3 allow non-loopback IPv6");
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET6, port, 0u, ip6_v4pub, 1u), "T3 allow non-loopback ::ffff:1.1.1.1");
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET6, port, 0u, NULL, 1u), "T3 NULL ipv6 ptr safe");
		}
		for (size_t p = 0; p < sizeof(allowPorts) / sizeof(allowPorts[0]); p++) {
			uint16_t port = allowPorts[p];
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET, port, 0x7f000001u, NULL, 1u), "T3 allow safe IPv4 port");
			CHECK(!rw_msbx_should_deny_app_connect(&st, RW_MSBX_VALCAT_APP_STORE,
			    RW_MSBX_AF_INET6, port, 0u, ip6_lo, 1u), "T3 allow safe IPv6 port");
		}
		CHECK(st.jbPortDenyCount == expectedDenies, "T3 exact jbPortDenyCount");
	}

	/* T4: rw_msbx_sandbox_check_should_deny() matrix */
	{
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, NULL, true, 1u),
		    "T4 NULL op => confined");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, NULL, false, 1u),
		    "T4 NULL op non-self => confined");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "", true, 1u),
		    "T4 empty op => confined");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-fork", true, 1u),
		    "T4 process-fork => denied");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-exec", true, 1u),
		    "T4 process-exec => denied");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-exec*", true, 1u),
		    "T4 process-exec* => denied");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-exec-interpreter", true, 1u),
		    "T4 process-exec-interpreter => denied");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "mach-task-name", true, 1u),
		    "T4 mach-task-name => denied");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-info-pidinfo", true, 1u),
		    "T4 process-info-pidinfo self => allowed");
		CHECK(rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-info-pidinfo", false, 1u),
		    "T4 process-info-pidinfo non-self => denied");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "mach-lookup", true, 1u),
		    "T4 mach-lookup => allowed");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "file-read-data", false, 1u),
		    "T4 file-read-data => allowed");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_PLATFORM, NULL, true, 1u),
		    "T4 PLATFORM NULL => allowed");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_PLATFORM, "process-fork", true, 1u),
		    "T4 PLATFORM process-fork => allowed");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_INVALID, "mach-task-name", false, 1u),
		    "T4 INVALID mach-task-name => allowed");
		CHECK(!rw_msbx_sandbox_check_should_deny(RW_MSBX_VALCAT_APP_STORE, "process-fork", true, 0u),
		    "T4 kill-switch process-fork => allowed");
	}

	/* T5: rw_msbx_should_deny_iokit_prop() matrix */
	{
		struct RwMiniSandboxState st;
		rw_msbx_state_init(&st);

		const char *hiddenProps[] = {
			"debug-enabled",
			"boot-manifest-hash",
			"IOKitBuildVersion",
			"IOKitDiagnostics",
			"hakios,test",
			"hakios,psci-osi",
		};
		const size_t nProps = sizeof(hiddenProps) / sizeof(hiddenProps[0]);
		for (size_t i = 0; i < nProps; i++) {
			CHECK(rw_msbx_should_deny_iokit_prop(&st, RW_MSBX_VALCAT_APP_STORE, hiddenProps[i], 1u),
			    "T5 APP_STORE deny hidden IOKit prop");
			CHECK(!rw_msbx_should_deny_iokit_prop(&st, RW_MSBX_VALCAT_PLATFORM, hiddenProps[i], 1u),
			    "T5 PLATFORM allow IOKit prop");
			CHECK(!rw_msbx_should_deny_iokit_prop(&st, RW_MSBX_VALCAT_INVALID, hiddenProps[i], 1u),
			    "T5 INVALID allow IOKit prop");
			CHECK(!rw_msbx_should_deny_iokit_prop(&st, RW_MSBX_VALCAT_APP_STORE, hiddenProps[i], 0u),
			    "T5 kill-switch allow IOKit prop");
		}
		CHECK(st.jbIokitDenyCount == nProps, "T5 exact jbIokitDenyCount");

		const char *allowedProps[] = {
			"model",
			"compatible",
			"IOPlatformUUID",
			"hakios",
			"debug-enable",
			"",
			NULL,
		};
		for (size_t i = 0; i < sizeof(allowedProps) / sizeof(allowedProps[0]); i++) {
			CHECK(!rw_msbx_should_deny_iokit_prop(&st, RW_MSBX_VALCAT_APP_STORE, allowedProps[i], 1u),
			    "T5 allow retail/safe IOKit prop");
		}
		CHECK(st.jbIokitDenyCount == nProps, "T5 jbIokitDenyCount unchanged");
		CHECK(rw_msbx_iokit_prop_is_diag_interesting("hakios,test"), "T5 diag keeps hakios,test");
		CHECK(rw_msbx_iokit_prop_is_diag_interesting("model"), "T5 diag keeps model");
		CHECK(rw_msbx_iokit_prop_is_diag_interesting("compatible"), "T5 diag keeps compatible");
		CHECK(!rw_msbx_iokit_prop_is_diag_interesting("IOSurfacePixelFormat"), "T5 diag skips noise");
	}

	/* T6: Mount/readdir/dir_read/write/sysctl/diag sanity */
	{
		struct RwMiniSandboxState st;
		rw_msbx_state_init(&st);

		CHECK(rw_msbx_should_hide_mount(&st, RW_MSBX_VALCAT_APP_STORE, "/annibale", "root_device", "apfs", 1u),
		    "T6 hide /annibale mount");
		CHECK(rw_msbx_should_hide_mount(&st, RW_MSBX_VALCAT_APP_STORE, "/redwood", "root_device", "apfs", 1u),
		    "T6 hide /redwood mount");
		CHECK(rw_msbx_should_hide_mount(&st, RW_MSBX_VALCAT_APP_STORE, "/Library/HAL", "/annibale/hal", "bindfs", 1u),
		    "T6 hide bindfs mount");
		CHECK(!rw_msbx_should_hide_mount(&st, RW_MSBX_VALCAT_APP_STORE, "/", "/dev/disk1s1s1", "apfs", 1u),
		    "T6 keep / mount");
		CHECK(!rw_msbx_should_hide_mount(&st, RW_MSBX_VALCAT_APP_STORE, "/private/var", "/dev/disk1s2", "apfs", 1u),
		    "T6 keep /private/var mount");
		CHECK(rw_msbx_should_deny_app_readdir(&st, RW_MSBX_VALCAT_APP_STORE, "/annibale", 1u),
		    "T6 deny readdir /annibale");
		CHECK(!rw_msbx_should_deny_app_readdir(&st, RW_MSBX_VALCAT_APP_STORE, "/annibale/lib", 1u),
		    "T6 allow readdir /annibale/lib");
		CHECK(!rw_msbx_should_deny_app_readdir(&st, RW_MSBX_VALCAT_APP_STORE, "/redwood/lib/RedwoodMetal.bundle", 1u),
		    "T6 allow readdir /redwood/lib/RedwoodMetal.bundle");
		CHECK(rw_msbx_should_deny_app_dir_read(&st, RW_MSBX_VALCAT_APP_STORE, "/Applications", 1u),
		    "T6 deny open /Applications");
		CHECK(rw_msbx_should_deny_app_sysctl(&st, RW_MSBX_VALCAT_APP_STORE, "kern.proc.all", false, 1u),
		    "T6 deny kern.proc.all");
		CHECK(!rw_msbx_should_deny_app_sysctl(&st, RW_MSBX_VALCAT_APP_STORE, "kern.proc.pid.123", false, 1u),
		    "T6 allow kern.proc.pid");
		CHECK(rw_msbx_jb_diag_path_is_noise("/System/Library/Frameworks/UIKit.framework/UIKit"),
		    "T6 diag path noise");
		CHECK(!rw_msbx_jb_diag_path_is_noise("/Applications/TrollStore.app"),
		    "T6 diag keeps TrollStore");
		CHECK(rw_msbx_jb_diag_sysctl_is_noise("hw.optional.arm64"),
		    "T6 diag sysctl noise");
		CHECK(!rw_msbx_jb_diag_sysctl_is_noise("kern.secure_kernel"),
		    "T6 diag keeps kern.secure_kernel");
	}

	/* T7: 6-thread x 10,000-op race & exact atomic counter sanity */
	{
		struct RwMiniSandboxState st;
		rw_msbx_state_init(&st);
		pthread_t th[6];
		struct WorkerArg args[6];
		for (uint32_t t = 0u; t < 6u; t++) {
			memset(&args[t], 0, sizeof(args[t]));
			args[t].st = &st;
			args[t].tid = t;
			assert(pthread_create(&th[t], NULL, race_worker, &args[t]) == 0);
		}
		uint32_t totUnk = 0u, totPriv = 0u, totErrLog = 0u;
		for (uint32_t t = 0u; t < 6u; t++) {
			assert(pthread_join(th[t], NULL) == 0);
			totUnk += args[t].unknownLogged;
			totPriv += args[t].privLogged;
			totErrLog += args[t].errLogged;
		}
		CHECK(st.jbHideCount == 120000u, "T7 exact 120k jbHideCount");
		CHECK(st.jbPortDenyCount == 120000u, "T7 exact 120k jbPortDenyCount");
		CHECK(st.jbIokitDenyCount == 60000u, "T7 exact 60k jbIokitDenyCount");
		CHECK(st.jbForkDenyCount == 60000u, "T7 exact 60k jbForkDenyCount");
		CHECK(st.jbSysctlDenyCount == 60000u, "T7 exact 60k jbSysctlDenyCount");
		CHECK(st.jbReaddirDenyCount == 60000u, "T7 exact 60k jbReaddirDenyCount");
		CHECK(st.jbMountHideCount == 60000u, "T7 exact 60k jbMountHideCount");
		CHECK(st.img4ConsoleDenied == 60000u, "T7 exact 60k img4ConsoleDenied");
		CHECK(st.img4BootargsDenied == 60000u, "T7 exact 60k img4BootargsDenied");
		CHECK(st.sbIssueOk + st.sbConsumeOk == 60000u, "T7 exact 60k sb ok ops");
		CHECK(st.sbErrCount == 24u && totErrLog == 24u, "T7 exact 24 err logs");
		CHECK(totUnk == 5u, "T7 exact 5 unknown syscalls");
		CHECK(totPriv == RW_MSBX_PRIV_SEEN_MAX && st.privSeenCount == RW_MSBX_PRIV_SEEN_MAX,
		    "T7 exact 32 deduped priv refusals");
	}

	printf("ANTI_DETECTION_HOST_SUMMARY: %d passed, %d failed\n", g_pass, g_fail);
	if (g_fail != 0) {
		return 1;
	}
	puts("TEST_ANTI_DETECTION_HOST_PASS");
	return 0;
}
'''


def strip_c_comments_and_strings(src: str, keep_strings: bool = False) -> str:
    """Strip C comments; optionally replace string/char literals with empty placeholders."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
        elif c == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
        elif c in ('"', "'"):
            quote = c
            start = i
            i += 1
            while i < n:
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            if keep_strings:
                out.append(src[start:i])
            else:
                out.append('""' if quote == '"' else "''")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def check_line_endings(path: Path) -> str:
    raw = path.read_bytes()
    crlf = raw.count(b"\r\n")
    bare_lf = raw.count(b"\n") - crlf
    bare_cr = raw.count(b"\r") - crlf
    assert bare_cr == 0, f"Bare CR found in {path}"
    assert not (crlf > 0 and bare_lf > 0), f"Mixed CRLF/LF line endings in {path} (crlf={crlf}, lf={bare_lf})"
    return f"CRLF({crlf})" if crlf else f"LF({bare_lf})"


def extract_c_func_body(code: str, func_name: str) -> str:
    """Extract the body of a C function definition, skipping forward declarations."""
    for m in re.finditer(rf"\b{re.escape(func_name)}\s*\(", code):
        # Find matching closing paren
        depth = 0
        pos = m.end() - 1
        while pos < len(code):
            if code[pos] == "(":
                depth += 1
            elif code[pos] == ")":
                depth -= 1
                if depth == 0:
                    break
            pos += 1
        assert depth == 0, f"Unbalanced parens in signature of {func_name}"
        after = pos + 1
        while after < len(code) and code[after].isspace():
            after += 1
        if after < len(code) and code[after] == "{":
            brace = after
            bdepth = 0
            for i in range(brace, len(code)):
                if code[i] == "{":
                    bdepth += 1
                elif code[i] == "}":
                    bdepth -= 1
                    if bdepth == 0:
                        return code[brace : i + 1]
            raise AssertionError(f"Unbalanced braces in {func_name}")
    raise AssertionError(f"Function definition not found: {func_name}")


def check_balanced_delimiters(code: str, label: str) -> None:
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    for ch in code:
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in (")", "]", "}"):
            assert stack and stack[-1] == ch, f"Unbalanced '{ch}' in {label}"
            stack.pop()
    assert not stack, f"Unclosed delimiter(s) {stack} in {label}"


def gate1_policy_header_static() -> None:
    assert POLICY_H.is_file(), f"Missing {POLICY_H}"
    eol = check_line_endings(POLICY_H)
    src = POLICY_H.read_text(encoding="utf-8")
    code_no_str = strip_c_comments_and_strings(src, keep_strings=False)
    code_with_str = strip_c_comments_and_strings(src, keep_strings=True)

    # Pure integer / zero FP ops
    assert not re.search(r"\b(float|double|long\s+double|_Float\w*)\b", code_no_str), \
        "Floating-point type found in MiniSandboxPolicyCore.h"
    assert not re.search(r"\b\d+\.\d+[fFlL]?\b", code_no_str), \
        "Floating-point literal found in MiniSandboxPolicyCore.h"
    assert "CONFIG_PROTECT" not in code_no_str, "CONFIG_PROTECT found in MiniSandboxPolicyCore.h"

    # Lock-free atomics, no locks/allocs/console
    assert "__atomic_" in code_no_str, "Expected lock-free __atomic_* intrinsics in MiniSandboxPolicyCore.h"
    for banned in ("lck_mtx", "IOLock", "pthread_mutex", "os_unfair_lock", "kalloc", "malloc", "calloc", "printf", "IOLog"):
        assert banned not in code_no_str, f"Forbidden call/type '{banned}' in MiniSandboxPolicyCore.h"

    # Verify literal lengths passed to strncmp / rw_msbx_path_eq_or_under / rw_msbx_path_is_direct_child
    pat = re.compile(
        r'\b(?:strncmp|rw_msbx_path_eq_or_under|rw_msbx_path_is_direct_child)\s*\(\s*[^,]+,\s*"((?:\\.|[^"\\])*)"\s*,\s*(\d+)u?\s*\)'
    )
    checked_lits = 0
    for m in pat.finditer(code_with_str):
        lit = bytes(m.group(1), "utf-8").decode("unicode_escape")
        declared = int(m.group(2))
        assert len(lit) == declared, (
            f"Length mismatch in MiniSandboxPolicyCore.h: {lit!r} has len {len(lit)}, declared {declared}"
        )
        checked_lits += 1
    assert checked_lits >= 50, f"Expected >=50 literal length checks, got {checked_lits}"

    # Verify /annibale/lib and /redwood/lib are NEVER in rw_msbx_is_jb_hidden_path
    hide_body = extract_c_func_body(code_with_str, "rw_msbx_is_jb_hidden_path")
    assert '"/annibale/lib"' not in hide_body, "/annibale/lib must NOT be hidden"
    assert '"/redwood/lib"' not in hide_body, "/redwood/lib must NOT be hidden"
    for req_lit in (
        '"/Applications/TrollStore.app"',
        '"/Applications/TrollStorePersistenceHelper.app"',
        '"/System/Library/LaunchDaemons/com.annibale."',
        '"/annibale/bin"',
        '"/var/jb"',
    ):
        assert req_lit in hide_body, f"Missing {req_lit} in rw_msbx_is_jb_hidden_path"

    leaf_body = extract_c_func_body(code_with_str, "rw_msbx_is_jb_leaf_name")
    assert '"com.annibale."' in leaf_body, "Missing com.annibale. in rw_msbx_is_jb_leaf_name"
    for gpu_cache in ('"RedwoodMetal"', '"com.redwood.turnip-cache"', '"org.unixnu.metal"'):
        assert gpu_cache in leaf_body, f"Missing preservation guard {gpu_cache}"

    port_body = extract_c_func_body(code_with_str, "rw_msbx_is_jb_probe_port")
    for p in ("22u", "44u", "2222u", "6969u", "8099u", "19836u", "27042u"):
        assert re.search(rf"\b{p}\b", port_body), f"Missing probe port {p} in rw_msbx_is_jb_probe_port"

    check_balanced_delimiters(code_no_str, "MiniSandboxPolicyCore.h")
    print(f"[gate1/policy-static] PASS ({eol}, FP=0, lock-free, {checked_lits} literal lengths OK)")


def _win_to_wsl_path(p: Path) -> str:
    s = str(p.resolve())
    if len(s) >= 3 and s[1] == ":" and s[2] in ("\\", "/"):
        drive = s[0].lower()
        rest = s[3:].replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return s.replace("\\", "/")


def _find_compilers() -> tuple[list[str], bool]:
    """Return (compiler_names, via_wsl)."""
    native = [c for c in ("clang", "gcc") if shutil.which(c)]
    if native:
        return native, False
    if os.name == "nt" and shutil.which("wsl"):
        found: list[str] = []
        for c in ("clang", "gcc"):
            r = subprocess.run(["wsl", "which", c], capture_output=True, encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout.strip():
                found.append(c)
        if found:
            return found, True
    return [], False


def _probe_and_run_c(cc: str, via_wsl: bool, src: Path, inc_dir: Path, td: Path, sanitizer: str) -> bool:
    exe = td / f"test_ad_{cc}_{sanitizer}"
    c_src = _win_to_wsl_path(src) if via_wsl else str(src)
    c_exe = _win_to_wsl_path(exe) if via_wsl else str(exe)
    c_inc = _win_to_wsl_path(inc_dir) if via_wsl else str(inc_dir)

    flags = ["-std=c11", "-O1", "-g", "-pthread", "-Wall", "-Wextra", "-Werror", f"-I{c_inc}"]
    if cc == "clang":
        flags.append("-Wshorten-64-to-32")

    env_prefix: list[str] = []
    run_env = os.environ.copy()
    if sanitizer == "asan":
        flags.append("-fsanitize=address,undefined")
        if via_wsl:
            env_prefix = ["env", "ASAN_OPTIONS=detect_leaks=1:abort_on_error=1",
                          "UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1"]
        else:
            run_env["ASAN_OPTIONS"] = "detect_leaks=1:abort_on_error=1"
            run_env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    elif sanitizer == "tsan":
        flags.append("-fsanitize=thread")
        if via_wsl:
            env_prefix = ["env", "TSAN_OPTIONS=halt_on_error=1:second_deadlock_stack=1"]
        else:
            run_env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"

    compile_cmd = (["wsl"] if via_wsl else []) + [cc, *flags, c_src, "-o", c_exe]
    cr = subprocess.run(compile_cmd, capture_output=True, encoding="utf-8", errors="replace")
    if cr.returncode != 0:
        err_text = cr.stderr or ""
        skip_markers = (
            "cannot find -l", "libclang_rt.", "libasan", "libtsan", "libubsan",
            "unsupported option", "sanitizer",
        )
        if sanitizer != "plain" and any(k in err_text for k in skip_markers):
            print(f"[gate2/{cc}/{sanitizer}] SKIP (sanitizer runtime unavailable)")
            return False
        raise AssertionError(f"Compile failed ({cc}/{sanitizer}):\n{err_text}")

    if sanitizer == "tsan":
        if via_wsl:
            import shlex
            q_exe = shlex.quote(c_exe)
            run_cmd = ["wsl", *env_prefix, "sh", "-c",
                       f"if command -v setarch >/dev/null 2>&1; then exec setarch $(uname -m) -R {q_exe}; else exec {q_exe}; fi"]
        else:
            setarch = shutil.which("setarch")
            if setarch:
                run_cmd = [setarch, os.uname().machine, "-R", c_exe]
            else:
                run_cmd = [c_exe]
    else:
        run_cmd = (["wsl"] if via_wsl else []) + env_prefix + [c_exe]
    rr = subprocess.run(run_cmd, env=run_env, capture_output=True, encoding="utf-8", errors="replace")
    if rr.stdout:
        print(f"[gate2/{cc}/{sanitizer}] {rr.stdout.strip()}")
    if rr.stderr and not via_wsl:
        print(f"[gate2/{cc}/{sanitizer}] {rr.stderr.strip()}", file=sys.stderr)
    elif rr.stderr and rr.returncode != 0:
        print(f"[gate2/{cc}/{sanitizer}] {rr.stderr.strip()}", file=sys.stderr)
    if rr.returncode != 0:
        raise AssertionError(f"Run failed ({cc}/{sanitizer}, rc={rr.returncode})")
    assert "TEST_ANTI_DETECTION_HOST_PASS" in (rr.stdout or "")
    return True


def gate2_c_host_tests() -> None:
    compilers, via_wsl = _find_compilers()
    if not compilers:
        raise AssertionError("No clang or gcc compiler found (natively or in WSL)")
    mode = "WSL" if via_wsl else "native"
    with tempfile.TemporaryDirectory(prefix="warsaw_ad_host_") as tmp:
        td = Path(tmp)
        src = td / "test_anti_detection.c"
        src.write_text(C_HOST_TEST, encoding="utf-8", newline="\n")
        for cc in compilers:
            if via_wsl or os.name != "nt":
                ran_any = _probe_and_run_c(cc, via_wsl, src, POLICY_H.parent, td, "asan")
                ran_any = _probe_and_run_c(cc, via_wsl, src, POLICY_H.parent, td, "tsan") or ran_any
                if not ran_any:
                    assert _probe_and_run_c(cc, via_wsl, src, POLICY_H.parent, td, "plain")
            else:
                assert _probe_and_run_c(cc, via_wsl, src, POLICY_H.parent, td, "plain")
    print(f"[gate2/c-host] PASS ({mode}, compilers={','.join(compilers)})")


def gate3_kern_minimac_static() -> None:
    assert MINIMAC_C.is_file(), f"Missing {MINIMAC_C}"
    eol = check_line_endings(MINIMAC_C)
    src = MINIMAC_C.read_text(encoding="utf-8")
    code_no_str = strip_c_comments_and_strings(src, keep_strings=False)
    code_with_str = strip_c_comments_and_strings(src, keep_strings=True)

    # Zero FP
    assert not re.search(r"\b(float|double|long\s+double|_Float\w*)\b", code_no_str), \
        "Floating-point type found in kern_minimac.c"

    # Must preserve warsaw-port symbols & includes
    required_preserved = [
        "miniamfi_blob_entitlements_init",
        "miniamfi_mark_entitlements_usable",
        "CS_DEBUGGED",
        "kern_minisandbox_container.inc",
        "kern_minisandbox_extension.inc",
        "miniamfi_match_constraint",
        "mpo_cred_label_destroy",
        "mpo_cred_label_associate",
        "mpo_cred_label_associate_fork",
        "mpo_cred_check_label_update_execve",
        "mpo_cred_label_update_execve",
        "mpo_proc_notify_exec_complete",
        "mpo_proc_notify_exit",
        "SANDBOX_SYSCALL_EXTENSION_RELEASE",
        "MINIAMFI_INSTALLED_BUNDLES",
        "MINIAMFI_PLATFORM_APPLICATION",
    ]
    for sym in required_preserved:
        haystack = code_with_str if sym.endswith(".inc") else code_no_str
        assert sym in haystack, f"warsaw-port symbol/include missing from kern_minimac.c: {sym}"

    # CS_DEBUGGED must actually be set inside miniamfi_mark_entitlements_usable
    usable_body = extract_c_func_body(code_no_str, "miniamfi_mark_entitlements_usable")
    assert "CS_DEBUGGED" in usable_body, "miniamfi_mark_entitlements_usable must keep CS_DEBUGGED"

    # Must wire new anti-detection hooks, jb_diag, and minimac_stats
    required_wired = [
        '#include "MiniSandboxPolicyCore.h"',
        ".mpo_socket_check_connect",
        ".mpo_iokit_check_filter_properties",
        ".mpo_iokit_check_get_property",
        ".mpo_system_check_sysctlbyname",
        ".mpo_proc_check_fork",
        ".mpo_vnode_check_open",
        ".mpo_vnode_check_create",
        ".mpo_vnode_check_access",
        ".mpo_vnode_check_readdir",
        "rw_msbx_sandbox_check_should_deny",
        "rw_msbx_record_syscall_first_seen",
        "rw_msbx_record_priv_refused",
        "rw_msbx_should_deny_bootargs_sysctl",
        "rw_msbx_should_deny_console_open",
        "minisandbox_log",
        "nx789j_minimac_stats",
        "nx789j_jb_diag_comm",
        "nx789j_jb_diag_log",
        "nx789j_jb_diag_log2",
        "rw_minimac_jb_diag_active",
        "rw_minimac_jb_diag_namei",
        "rw_minimac_jb_diag_csops",
        "rw_jb_diag_push",
    ]
    for sym in required_wired:
        haystack = code_with_str if sym.startswith("#include") else code_no_str
        assert sym in haystack, f"Missing required wiring in kern_minimac.c: {sym}"

    # Ensure jb_diag functions are real implementations, not empty stubs
    for fn in ("rw_minimac_jb_diag_active", "rw_minimac_jb_diag_namei", "rw_minimac_jb_diag_csops"):
        body = extract_c_func_body(code_no_str, fn)
        assert "rw_jb_diag" in body or "g_jb_diag" in body, f"{fn} looks like an empty stub"

    # Hot-path lock-free/alloc-free check
    for fn in (
        "minisandbox_vnode_check_open",
        "minisandbox_vnode_check_create",
        "minisandbox_vnode_check_access",
        "minisandbox_vnode_check_readdir",
        "minisandbox_proc_check_fork",
        "minisandbox_socket_check_connect",
        "minisandbox_system_check_sysctlbyname",
        "minisandbox_iokit_check_filter_properties",
        "minisandbox_iokit_check_get_property",
    ):
        body = extract_c_func_body(code_no_str, fn)
        for banned in ("kalloc", "malloc", "IOLock", "lck_mtx", "printf", "IOLog", "copyin", "copyout"):
            assert banned not in body, f"Hot-path {fn}() must not call {banned}"

    # Check _Static_assert parity guards
    assert "_Static_assert(FWRITE == RW_MSBX_FWRITE" in code_no_str
    assert "_Static_assert(makedev(0, 0) == RW_MSBX_CONSOLE_RDEV" in code_no_str
    assert "_Static_assert(CS_ADHOC == RW_MSBX_CS_ADHOC" in code_no_str

    # Balanced delimiters
    check_balanced_delimiters(code_no_str, "kern_minimac.c")

    # Heuristic check for unreferenced `static` function definitions (excluding #if-guarded noise)
    static_fn_pat = re.compile(
        r"^\s*static\s+(?!inline\b)[A-Za-z_][\w\s\*]*?\b([a-zA-Z_]\w*)\s*\([^;]*\)\s*\{",
        re.M,
    )
    unused_fns: list[str] = []
    for m in static_fn_pat.finditer(code_no_str):
        fname = m.group(1)
        if fname in ("if", "for", "while", "switch"):
            continue
        occurrences = len(re.findall(rf"\b{re.escape(fname)}\b", code_no_str))
        if occurrences < 2:
            unused_fns.append(fname)
    assert not unused_fns, f"Possibly unused static function(s) in kern_minimac.c: {unused_fns}"

    print(f"[gate3/minimac-static] PASS ({eol}, FP=0, warsaw symbols & new hooks verified, 0 unused static fns)")


def gate4_patcher_static_and_fixtures() -> None:
    assert PATCHER_PY.is_file(), f"Missing {PATCHER_PY}"
    py_compile.compile(str(PATCHER_PY), doraise=True)
    src = PATCHER_PY.read_text(encoding="utf-8")

    required_tokens = [
        "retflags &= ~CS_DEBUGGED;",
        "CS_VALID",
        "rw_minimac_jb_diag_csops",
        "rw_minimac_jb_diag_namei",
        "_jb_c1 == 'a'",
        "MFSNAMELEN",
        "patch_kern_mib",
        "CPUFAMILY_ARM_TILOS",
    ]
    for tok in required_tokens:
        assert tok in src, f"Missing required token in apply_kernel_v78.py: {tok}"

    assert "systemcalls.c" not in src, "apply_kernel_v78.py must NOT patch systemcalls.c"
    assert "patch_kern_mib(xnu_src)" in src, "main() must call patch_kern_mib(xnu_src)"

    # Load module and verify synthetic fixture application + idempotency + upgrade
    spec = importlib.util.spec_from_file_location("apply_kernel_v78", PATCHER_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    with tempfile.TemporaryDirectory(prefix="warsaw_patcher_fix_") as tmp:
        xnu = Path(tmp) / "xnu"
        (xnu / "bsd/kern").mkdir(parents=True)
        (xnu / "bsd/vfs").mkdir(parents=True)

        # 1. kern_proc.c (fresh)
        kp = xnu / "bsd/kern/kern_proc.c"
        kp.write_text(
            "\t\tif (uaddr != USER_ADDR_NULL) {\n"
            "\t\t\terror = copyout(&retflags, uaddr, sizeof(uint32_t));\n"
            "\t\t}\n"
            "\t\tidentity = ops == CS_OPS_TEAMID ? csproc_get_teamid(pt) : cs_identity_get(pt);\n"
            "\t\tproc_unlock(pt);\n"
            "\n"
            "\t\tif (identity == NULL) {\n",
            encoding="utf-8",
        )
        mod.patch_kern_proc(xnu)
        kp_after = kp.read_text(encoding="utf-8")
        assert "retflags &= ~CS_DEBUGGED;" in kp_after
        assert "CS_VALID" in kp_after
        assert "rw_minimac_jb_diag_csops" in kp_after
        assert "miniamfi_copy_teamid" in kp_after
        mod.patch_kern_proc(xnu)  # idempotent re-run
        assert kp.read_text(encoding="utf-8") == kp_after

        # 1b. kern_proc.c (upgrade from legacy warsaw-port patch without CS_DEBUGGED clear)
        kp_legacy = (
            "\t\t{\n"
            "\t\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
            "\t\t\tif (pt == current_proc() && rw_minimac_is_app_store_hidden(pt)) {\n"
            "\t\t\t\tretflags |= (CS_HARD | CS_KILL | CS_RESTRICT | CS_ENFORCEMENT | CS_REQUIRE_LV | CS_ENTITLEMENTS_VALIDATED);\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\tif (uaddr != USER_ADDR_NULL) {\n"
            "\t\t\terror = copyout(&retflags, uaddr, sizeof(uint32_t));\n"
            "\t\t}\n"
            "\t\tuint32_t rw_csflags = proc_getcsflags(pt);\n"
            "\t\tidentity = ops == CS_OPS_TEAMID ? csproc_get_teamid(pt) : cs_identity_get(pt);\n"
            "\t\tproc_unlock(pt);\n"
            "\n"
            "\t\tchar rw_synth_teamid[CS_MAX_TEAMID_LEN];\n"
            "\t\tif (ops == CS_OPS_TEAMID && identity == NULL && (rw_csflags & CS_PLATFORM_BINARY) == 0) {\n"
            "\t\t\textern int miniamfi_copy_teamid(struct proc *proc, char *out_buf, size_t out_size);\n"
            "\t\t\tif (miniamfi_copy_teamid(pt, rw_synth_teamid, sizeof(rw_synth_teamid)) == 0 &&\n"
            "\t\t\t    rw_synth_teamid[0] != '\\0') {\n"
            "\t\t\t\tidentity = rw_synth_teamid;\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\tif (identity == NULL) {\n"
        )
        kp.write_text(kp_legacy, encoding="utf-8")
        mod.patch_kern_proc(xnu)
        kp_upgraded = kp.read_text(encoding="utf-8")
        assert "retflags &= ~CS_DEBUGGED;" in kp_upgraded, "Legacy kern_proc.c failed to upgrade"
        assert "CS_VALID" in kp_upgraded
        assert "rw_minimac_jb_diag_csops" in kp_upgraded

        # 2. vfs_lookup.c
        vl = xnu / "bsd/vfs/vfs_lookup.c"
        vl.write_text(
            "\tndp->ni_pathlen = (u_int)bytes_copied;\n"
            "\tbytes_copied = 0;\n"
            "\t{\n"
            "\t\t\t\tvolfs_vp = NULLVP;\n"
            "\t\t\t}\n"
            "\n"
            "\t\t\treturn 0;\n"
            "\t\t}\n"
            "\t\tvolfs_vp = NULLVP;\n"
            "\t}\n"
            "\n"
            "\tif ((cnp->cn_flags & HASBUF)) {\n"
            "\t\tcnp->cn_flags &= ~HASBUF;\n"
            "\t\tnamei_free(cnp->cn_pnbuf, cnp->cn_pnlen);\n"
            "\t}\n",
            encoding="utf-8",
        )
        mod.patch_vfs_lookup(xnu)
        vl_after = vl.read_text(encoding="utf-8")
        assert "_jb_c1 == 'a'" in vl_after
        assert "rw_minimac_jb_diag_namei" in vl_after
        mod.patch_vfs_lookup(xnu)
        assert vl.read_text(encoding="utf-8") == vl_after

        # 3. vfs_syscalls.c
        vs = xnu / "bsd/vfs/vfs_syscalls.c"
        vs.write_text(
            "\tif (fstp->sfsp && fstp->count < fstp->maxcount) {\n"
            "#if CONFIG_MACF\n"
            "\t\terror = mac_mount_check_stat(ctx, mp);\n"
            "\tif (fstp->sfsp && fstp->count < fstp->maxcount) {\n"
            "#if CONFIG_MACF\n"
            "\t\terror = mac_mount_check_stat(vfs_context_current(), mp);\n"
            "\tvfs_getfstypename(mp, sfs->f_fstypename, MFSTYPENAMELEN);\n"
            "\tstrlcpy(&sfs->f_mntonname[0], &vsfs->f_mntonname[0], MAXPATHLEN);\n"
            "\tstrlcpy(&sfs->f_mntfromname[0], &vsfs->f_mntfromname[0], MAXPATHLEN);\n"
            "\t\tvfs_getfstypename(mp, sfs.f_fstypename, MFSNAMELEN);\n"
            "\t\tstrlcpy(&sfs.f_mntonname[0], &sfsp->f_mntonname[0], MNAMELEN);\n"
            "\t\tstrlcpy(&sfs.f_mntfromname[0], &sfsp->f_mntfromname[0], MNAMELEN);\n",
            encoding="utf-8",
        )
        mod.patch_vfs_syscalls(xnu)
        vs_after = vs.read_text(encoding="utf-8")
        assert "rw_minimac_should_hide_mount" in vs_after
        assert 'strlcpy(sfs->f_fstypename, "apfs", MFSTYPENAMELEN);' in vs_after
        assert 'strlcpy(sfs.f_fstypename, "apfs", MFSNAMELEN);' in vs_after
        mod.patch_vfs_syscalls(xnu)
        assert vs.read_text(encoding="utf-8") == vs_after

        # 4. kern_mib.c
        km = xnu / "bsd/kern/kern_mib.c"
        km.write_text(
            "\t\t{\n"
            "\t\t\tcpufamily = cpuid_get_cpufamily();\n"
            "\t\t}\n",
            encoding="utf-8",
        )
        mod.patch_kern_mib(xnu)
        km_after = km.read_text(encoding="utf-8")
        assert "CPUFAMILY_ARM_TILOS" in km_after
        mod.patch_kern_mib(xnu)
        assert km.read_text(encoding="utf-8") == km_after

    print("[gate4/patcher-static] PASS (py_compile OK, markers OK, no systemcalls.c, fixtures & idempotency OK)")


def main() -> int:
    gate1_policy_header_static()
    gate2_c_host_tests()
    gate3_kern_minimac_static()
    gate4_patcher_static_and_fixtures()
    print("ALL_ANTI_DETECTION_HOST_CHECKS_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
