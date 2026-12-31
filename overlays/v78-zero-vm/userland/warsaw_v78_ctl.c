// SPDX-License-Identifier: GPL-3.0-or-later
// Adapted for warsaw-port from GIT-LINCC/nx789j-hakios-ios26 (userland/redwood_bio_ctl.c).
// Standalone pure-C controller for v78 zero-VM Apple ID / App Store / iCloud / APNs.
// Contains zero biometric / camera / Goodix hardware dependencies.

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

#include "redwood_anisette_util.h"

#define WARSAW_MOBILE_UID         501u
#define WARSAW_MOBILE_GID         501u
#define RW_APNS_TOKEN_DIR         "/private/var/hakios_sapd"
#define RW_APNS_TOKEN_PATH        "/private/var/hakios_sapd/apns_token.txt"
#define RW_APNS_TOKEN_TMP_PATH    "/private/var/hakios_sapd/apns_token.txt.tmp"
#define RW_APNS_TOKEN_MIN_HEX     64u
#define RW_APNS_TOKEN_MAX_HEX     128u
#define RW_STORE_COMPAT_PATH      "/private/var/hakios_sapd/store_compat_all.txt"
#define RW_STORE_COMPAT_TMP_PATH  "/private/var/hakios_sapd/store_compat_all.txt.tmp"
#define RW_APNS_P12_PRIMARY       "/private/var/hakios_sapd/apns_identity.p12"
#define RW_APNS_P12_FALLBACK      "/private/var/mobile/Library/ApplePushService/apns_identity.p12"
#define RW_FPDEC_ARMED_PATH       "/private/var/containers/Bundle/Application/.rw_fpdec_armed"
#define RW_FPDEC_CRED_DIR         "/private/var/hakios/fairplay"

static bool
parse_http_resp(const uint8_t *buf, size_t len, int *status_out, size_t *body_len_out)
{
	if (status_out != NULL) *status_out = 0;
	if (body_len_out != NULL) *body_len_out = 0u;
	if (buf == NULL || len < 12u) return false;
	if (memcmp(buf, "HTTP/1.", 7u) != 0) return false;
	int code = (buf[9] - '0') * 100 + (buf[10] - '0') * 10 + (buf[11] - '0');
	if (code < 100 || code > 599) return false;

	size_t hdr_end = 0u;
	for (size_t i = 0u; i + 3u < len; i++) {
		if (buf[i] == '\r' && buf[i + 1u] == '\n' && buf[i + 2u] == '\r' && buf[i + 3u] == '\n') {
			hdr_end = i + 4u;
			break;
		}
	}
	if (hdr_end == 0u || hdr_end > len) return false;
	if (status_out != NULL) *status_out = code;
	if (body_len_out != NULL) *body_len_out = len - hdr_end;
	return true;
}

static bool
probe_http_get_body(const char *url, int *http_code_out, char *body_out, size_t body_cap, size_t *body_len_out)
{
	if (http_code_out != NULL) *http_code_out = 0;
	if (body_len_out != NULL) *body_len_out = 0u;
	if (body_out != NULL && body_cap > 0u) body_out[0] = '\0';

	char host[128], path[192], port_s[16];
	uint16_t port = 0u;
	if (!rw_anisette_parse_http_endpoint(url, host, sizeof(host), &port, path, sizeof(path))) {
		return false;
	}
	snprintf(port_s, sizeof(port_s), "%u", (unsigned)port);

	struct addrinfo hints, *res = NULL;
	memset(&hints, 0, sizeof(hints));
	hints.ai_family = AF_INET;
	hints.ai_socktype = SOCK_STREAM;
	if (getaddrinfo(host, port_s, &hints, &res) != 0 || res == NULL) {
		return false;
	}

	int sock = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
	if (sock < 0) {
		freeaddrinfo(res);
		return false;
	}
	bool is_loopback = (strcmp(host, "127.0.0.1") == 0 || strcmp(host, "localhost") == 0);
	struct timeval tv = { .tv_sec = is_loopback ? 16 : 3, .tv_usec = 0 };
	(void)setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	(void)setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
	if (connect(sock, res->ai_addr, res->ai_addrlen) != 0) {
		close(sock);
		freeaddrinfo(res);
		return false;
	}
	freeaddrinfo(res);

	char req[512];
	int rlen = snprintf(req, sizeof(req),
	    "GET %s HTTP/1.0\r\nHost: %s:%u\r\nAccept: application/json\r\nConnection: close\r\n\r\n",
	    path, host, (unsigned)port);
	if (rlen <= 0 || (size_t)rlen >= sizeof(req)) {
		close(sock);
		return false;
	}
	size_t sent = 0u;
	while (sent < (size_t)rlen) {
		ssize_t w = send(sock, req + sent, (size_t)rlen - sent, 0);
		if (w < 0 && errno == EINTR) continue;
		if (w <= 0) {
			close(sock);
			return false;
		}
		sent += (size_t)w;
	}

	uint8_t resp[8192];
	size_t total = 0u;
	while (total < sizeof(resp) - 1u) {
		ssize_t r = recv(sock, resp + total, sizeof(resp) - 1u - total, 0);
		if (r < 0 && errno == EINTR) continue;
		if (r <= 0) break;
		total += (size_t)r;
	}
	close(sock);
	resp[total] = '\0';

	int code = 0;
	size_t blen = 0u;
	if (!parse_http_resp(resp, total, &code, &blen)) {
		return false;
	}
	if (http_code_out != NULL) *http_code_out = code;
	if (code != 200 || blen == 0u || blen > total) {
		return false;
	}
	const char *body = (const char *)(resp + (total - blen));
	if (body_out != NULL && body_cap > 1u) {
		size_t cp = blen < body_cap - 1u ? blen : body_cap - 1u;
		memcpy(body_out, body, cp);
		body_out[cp] = '\0';
		if (body_len_out != NULL) *body_len_out = cp;
	} else if (body_len_out != NULL) {
		*body_len_out = blen;
	}
	return true;
}

static bool
find_json_bool(const char *body, size_t body_len, const char *key, bool *val_out)
{
	if (val_out != NULL) *val_out = false;
	if (body == NULL || body_len == 0u || key == NULL || key[0] == '\0') return false;
	size_t klen = strlen(key);
	if (klen + 3u >= body_len) return false;

	for (size_t i = 0u; i + klen + 2u < body_len; i++) {
		if (body[i] != '"') continue;
		if (memcmp(body + i + 1u, key, klen) != 0) continue;
		if (body[i + 1u + klen] != '"') continue;

		size_t pos = i + 2u + klen;
		while (pos < body_len && (body[pos] == ' ' || body[pos] == '\t' || body[pos] == '\r' || body[pos] == '\n')) pos++;
		if (pos >= body_len || body[pos] != ':') continue;
		pos++;
		while (pos < body_len && (body[pos] == ' ' || body[pos] == '\t' || body[pos] == '\r' || body[pos] == '\n')) pos++;
		if (pos + 4u <= body_len && memcmp(body + pos, "true", 4u) == 0 &&
		    (pos + 4u == body_len || body[pos + 4u] == ',' || body[pos + 4u] == '}' ||
		     body[pos + 4u] == ' ' || body[pos + 4u] == '\t' || body[pos + 4u] == '\r' || body[pos + 4u] == '\n')) {
			if (val_out != NULL) *val_out = true;
			return true;
		}
		if (pos + 5u <= body_len && memcmp(body + pos, "false", 5u) == 0 &&
		    (pos + 5u == body_len || body[pos + 5u] == ',' || body[pos + 5u] == '}' ||
		     body[pos + 5u] == ' ' || body[pos + 5u] == '\t' || body[pos + 5u] == '\r' || body[pos + 5u] == '\n')) {
			if (val_out != NULL) *val_out = false;
			return true;
		}
		return false;
	}
	return false;
}

static bool
probe_health_http(const char *base_url, int *http_code_out, char *plat_out, size_t plat_cap, bool *login_code_out)
{
	char full[384], body[4096];
	size_t blen = strlen(base_url), rlen = 0u;
	if (plat_out != NULL && plat_cap > 0u) {
		snprintf(plat_out, plat_cap, "unknown");
	}
	if (login_code_out != NULL) *login_code_out = false;
	while (blen > 0u && base_url[blen - 1u] == '/') blen--;
	int n = snprintf(full, sizeof(full), "%.*s/health", (int)blen, base_url);
	if (n <= 0 || (size_t)n >= sizeof(full)) return false;
	if (!probe_http_get_body(full, http_code_out, body, sizeof(body), &rlen)) {
		return false;
	}
	bool has_plat = rw_anisette_find_json_value(body, rlen, "adi_platform", plat_out, plat_cap);
	if (!has_plat && plat_out != NULL && plat_cap > 0u) {
		snprintf(plat_out, plat_cap, "unknown");
	}
	bool lc = false;
	bool has_lc = find_json_bool(body, rlen, "login_code", &lc);
	if (login_code_out != NULL) *login_code_out = has_lc && lc;
	return has_plat || has_lc;
}

static bool
probe_anisette_http(const char *url, int *http_code_out, bool *has_mid_out,
    bool *has_otp_out, bool *has_lu_out, uint64_t *rinfo_out)
{
	char body[4096];
	size_t blen = 0u;
	if (has_mid_out != NULL) *has_mid_out = false;
	if (has_otp_out != NULL) *has_otp_out = false;
	if (has_lu_out != NULL) *has_lu_out = false;
	if (rinfo_out != NULL) *rinfo_out = RW_ANISETTE_DEFAULT_RINFO;
	if (!probe_http_get_body(url, http_code_out, body, sizeof(body), &blen)) {
		return false;
	}
	return rw_anisette_check_json_body(body, blen, has_mid_out, has_otp_out, has_lu_out, rinfo_out);
}

static bool
probe_store_amd_http(const char *base_url, int *http_code_out, bool *has_mid_out, bool *has_otp_out)
{
	char full[384], body[4096];
	size_t blen = strlen(base_url), rlen = 0u;
	if (has_mid_out != NULL) *has_mid_out = false;
	if (has_otp_out != NULL) *has_otp_out = false;
	while (blen > 0u && base_url[blen - 1u] == '/') blen--;
	int n = snprintf(full, sizeof(full), "%.*s/store", (int)blen, base_url);
	if (n <= 0 || (size_t)n >= sizeof(full)) return false;
	if (!probe_http_get_body(full, http_code_out, body, sizeof(body), &rlen)) {
		return false;
	}
	return rw_anisette_check_store_json_body(body, rlen, has_mid_out, has_otp_out);
}

static bool
probe_kbsync_http(const char *base_url, int *http_code_out, bool *has_kb_out, uint64_t *bytes_out)
{
	char full[384], body[4096];
	size_t blen = strlen(base_url), rlen = 0u;
	if (has_kb_out != NULL) *has_kb_out = false;
	if (bytes_out != NULL) *bytes_out = 0ULL;
	while (blen > 0u && base_url[blen - 1u] == '/') blen--;
	int n = snprintf(full, sizeof(full), "%.*s/kbsync?dsid=1", (int)blen, base_url);
	if (n <= 0 || (size_t)n >= sizeof(full)) return false;
	if (!probe_http_get_body(full, http_code_out, body, sizeof(body), &rlen)) {
		return false;
	}
	return rw_anisette_check_kbsync_json_body(body, rlen, has_kb_out, bytes_out);
}

static bool
rw_apns_normalize_hex(const char *raw, char *out, size_t cap, size_t *len_out)
{
	if (out != NULL && cap > 0u) out[0] = '\0';
	if (len_out != NULL) *len_out = 0u;
	if (raw == NULL || out == NULL || cap <= RW_APNS_TOKEN_MAX_HEX) return false;

	const char *s = raw;
	while (*s == ' ' || *s == '\t' || *s == '\r' || *s == '\n') s++;
	size_t raw_len = strlen(s);
	while (raw_len > 0u && (s[raw_len - 1u] == ' ' || s[raw_len - 1u] == '\t' ||
	    s[raw_len - 1u] == '\r' || s[raw_len - 1u] == '\n')) {
		raw_len--;
	}
	if (raw_len < RW_APNS_TOKEN_MIN_HEX || raw_len > RW_APNS_TOKEN_MAX_HEX || (raw_len & 1u) != 0u) {
		return false;
	}
	for (size_t i = 0u; i < raw_len; i++) {
		unsigned char c = (unsigned char)s[i];
		if ((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')) out[i] = (char)c;
		else if (c >= 'A' && c <= 'F') out[i] = (char)(c - 'A' + 'a');
		else { out[0] = '\0'; return false; }
	}
	out[raw_len] = '\0';
	if (len_out != NULL) *len_out = raw_len;
	return true;
}

static int
cmd_status(void)
{
	printf("hakios_fp_dev: %s\n", access("/dev/hakios_fp", F_OK) == 0 ? "PRESENT" : "ABSENT");
	printf("bin_anisetted: %s\n", access("/annibale/bin/redwood_anisetted", X_OK) == 0 ? "OK" : "ABSENT");
	printf("bin_nacd:      %s\n", access("/annibale/bin/redwood_nacd", X_OK) == 0 ? "OK" : "ABSENT");
	printf("bin_fpdec:     %s\n", access("/annibale/bin/redwood_fpdec", X_OK) == 0 ? "OK" : "ABSENT");
	printf("lib_store26:   %s\n", access("/annibale/lib/libredwood26_store.dylib", R_OK) == 0 ? "OK" : "ABSENT");
	printf("lib_fp26:      %s\n", access("/annibale/lib/libredwood26_fp.dylib", R_OK) == 0 ? "OK" : "ABSENT");
	printf("anisette_gate: %s\n", access(RW_ANISETTE_URL_PATH, R_OK) == 0 ? "ENABLED" : "OFF");
	printf("fp_armed:      %s\n", access(RW_FPDEC_ARMED_PATH, F_OK) == 0 ? "ARMED" : "NOT_YET");
	printf("fp_cred_dir:   %s\n", access(RW_FPDEC_CRED_DIR, F_OK) == 0 ? "EXISTS" : "ABSENT");
	printf("apns_p12:      primary=%s fallback=%s\n",
	    access(RW_APNS_P12_PRIMARY, R_OK) == 0 ? "OK" : "ABSENT",
	    access(RW_APNS_P12_FALLBACK, R_OK) == 0 ? "OK" : "ABSENT");
	return 0;
}

static int
cmd_health(void)
{
	int hhttp = 0;
	char adi_plat[32];
	bool has_login_code = false;
	bool hok = probe_health_http("http://127.0.0.1:6969", &hhttp, adi_plat, sizeof(adi_plat), &has_login_code);
	printf("ANISETTE_HEALTH_%s http=%d adi_platform=%s login_code=%s\n",
	    hok ? "PASS" : "FAIL", hhttp, adi_plat, has_login_code ? "true" : "false");
	return hok ? 0 : 1;
}

static int
cmd_apns_token(int argc, char **argv)
{
	const char *sub = (argc >= 3) ? argv[2] : "status";
	if (strcmp(sub, "status") == 0) {
		int fd = open(RW_APNS_TOKEN_PATH, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
		if (fd < 0) {
			printf("APNS_TOKEN=%s path=%s\n", errno == ENOENT ? "absent" : "error", RW_APNS_TOKEN_PATH);
			return errno == ENOENT ? 0 : 1;
		}
		char raw[RW_APNS_TOKEN_MAX_HEX + 32u], norm[RW_APNS_TOKEN_MAX_HEX + 1u];
		ssize_t n = read(fd, raw, sizeof(raw) - 1u);
		close(fd);
		if (n <= 0) return 1;
		raw[n] = '\0';
		size_t tlen = 0u;
		if (!rw_apns_normalize_hex(raw, norm, sizeof(norm), &tlen)) return 1;
		printf("APNS_TOKEN=configured len=%zu preview=%.4s...%.4s\n", tlen, norm, norm + (tlen - 4u));
		memset(raw, 0, sizeof(raw));
		memset(norm, 0, sizeof(norm));
		return 0;
	}
	if (strcmp(sub, "set") == 0 && argc >= 4) {
		char norm[RW_APNS_TOKEN_MAX_HEX + 2u];
		size_t tlen = 0u;
		if (!rw_apns_normalize_hex(argv[3], norm, sizeof(norm) - 1u, &tlen)) {
			memset(norm, 0, sizeof(norm));
			printf("APNS_TOKEN_SET=fail reason=invalid_hex\n");
			return 2;
		}
		(void)mkdir(RW_APNS_TOKEN_DIR, 0755);
		int fd = open(RW_APNS_TOKEN_TMP_PATH, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
		if (fd < 0) return 1;
		norm[tlen] = '\n';
		ssize_t w = write(fd, norm, tlen + 1u);
		(void)fchmod(fd, 0644);
		(void)fchown(fd, WARSAW_MOBILE_UID, WARSAW_MOBILE_GID);
		(void)fsync(fd);
		close(fd);
		memset(norm, 0, sizeof(norm));
		if (w != (ssize_t)(tlen + 1u) || rename(RW_APNS_TOKEN_TMP_PATH, RW_APNS_TOKEN_PATH) != 0) {
			unlink(RW_APNS_TOKEN_TMP_PATH);
			return 1;
		}
		printf("APNS_TOKEN_SET=ok len=%zu\n", tlen);
		return 0;
	}
	if (strcmp(sub, "clear") == 0) {
		if (unlink(RW_APNS_TOKEN_PATH) != 0 && errno != ENOENT) return 1;
		printf("APNS_TOKEN_CLEAR=ok path=%s\n", RW_APNS_TOKEN_PATH);
		return 0;
	}
	printf("Usage: warsaw_v78_ctl apns-token <status|set <hex>|clear>\n");
	return 2;
}

int
main(int argc, char **argv)
{
	const char *cmd = argc >= 2 ? argv[1] : "status";
	if (strcmp(cmd, "status") == 0) {
		return cmd_status();
	}
	if (strcmp(cmd, "health") == 0) {
		return cmd_health();
	}
	if (strcmp(cmd, "anisette") == 0) {
		if (argc < 3) {
			char raw[320] = "", clean[320] = "";
			int fd = open(RW_ANISETTE_URL_PATH, O_RDONLY);
			if (fd >= 0) {
				ssize_t n = read(fd, raw, sizeof(raw) - 1u);
				close(fd);
				if (n > 0) {
					raw[n] = '\0';
					if (rw_anisette_sanitize_url(raw, clean, sizeof(clean))) {
						printf("ANISETTE_RELAY=%s\n", clean);
						return 0;
					}
				}
			}
			printf("ANISETTE_RELAY=off\n");
			return 0;
		}
		if (strcmp(argv[2], "off") == 0) {
			unlink(RW_ANISETTE_URL_PATH);
			int sh_http = 0;
			(void)probe_http_get_body("http://127.0.0.1:6969/shutdown", &sh_http, NULL, 0u, NULL);
			printf("ANISETTE_RELAY_SET=off\n");
			return 0;
		}
		if (strcmp(argv[2], "reprovision") == 0) {
			const char *url = "http://127.0.0.1:6969/reprovision";
			if (argc >= 4) {
				if (strcmp(argv[3], "mac") == 0) url = "http://127.0.0.1:6969/reprovision?platform=mac";
				else if (strcmp(argv[3], "iphone") == 0 || strcmp(argv[3], "ios") == 0) url = "http://127.0.0.1:6969/reprovision?platform=iphone";
				else { printf("Invalid platform (use mac or iphone)\n"); return 2; }
			}
			int ahttp = 0;
			bool amid = false, aotp = false, alu = false;
			uint64_t arinfo = 0ULL;
			bool aok = probe_anisette_http(url, &ahttp, &amid, &aotp, &alu, &arinfo);
			printf("ANISETTE_REPROVISION_%s http=%d mid=%d otp=%d lu=%d rinfo=%llu\n",
			    aok ? "PASS" : "FAIL", ahttp, amid ? 1 : 0, aotp ? 1 : 0, alu ? 1 : 0, (unsigned long long)arinfo);
			return aok ? 0 : 1;
		}
		if (strcmp(argv[2], "reprovision-store") == 0) {
			int shttp = 0;
			bool smid = false, sotp = false;
			char body[4096];
			size_t rlen = 0u;
			bool sok = probe_http_get_body("http://127.0.0.1:6969/store?reprovision=1", &shttp, body, sizeof(body), &rlen) &&
			    rw_anisette_check_store_json_body(body, rlen, &smid, &sotp);
			printf("ANISETTE_REPROVISION_STORE_%s http=%d amd_m=%d amd=%d\n",
			    sok ? "PASS" : "FAIL", shttp, smid ? 1 : 0, sotp ? 1 : 0);
			return sok ? 0 : 1;
		}
		const char *url_arg = strcmp(argv[2], "local") == 0 ? "http://127.0.0.1:6969" : argv[2];
		char clean[320] = "";
		if (!rw_anisette_sanitize_url(url_arg, clean, sizeof(clean))) {
			printf("Invalid Anisette URL\n");
			return 2;
		}
		(void)mkdir(RW_APNS_TOKEN_DIR, 0755);
		int fd = open(RW_ANISETTE_URL_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644);
		if (fd < 0) return 3;
		size_t clen = strlen(clean);
		ssize_t w1 = write(fd, clean, clen);
		ssize_t w2 = write(fd, "\n", 1);
		(void)fchmod(fd, 0644);
		(void)fchown(fd, WARSAW_MOBILE_UID, WARSAW_MOBILE_GID);
		close(fd);
		if (w1 != (ssize_t)clen || w2 != 1) return 3;
		printf("ANISETTE_RELAY_SET=%s\n", clean);
		return 0;
	}
	if (strcmp(cmd, "test-anisette") == 0) {
		char url[320] = "";
		if (argc >= 3) {
			if (!rw_anisette_sanitize_url(argv[2], url, sizeof(url))) return 2;
		} else {
			char raw[320] = "";
			int fd = open(RW_ANISETTE_URL_PATH, O_RDONLY);
			if (fd >= 0) {
				ssize_t n = read(fd, raw, sizeof(raw) - 1u);
				close(fd);
				if (n > 0) {
					raw[n] = '\0';
					(void)rw_anisette_sanitize_url(raw, url, sizeof(url));
				}
			}
			if (url[0] == '\0') {
				printf("ANISETTE_TEST_OFF\n");
				return 2;
			}
		}
		int ahttp = 0, shttp = 0, khttp = 0;
		bool amid = false, aotp = false, alu = false, smid = false, sotp = false, has_kb = false;
		uint64_t arinfo = 0ULL, kb_bytes = 0ULL;
		bool aok = probe_anisette_http(url, &ahttp, &amid, &aotp, &alu, &arinfo);
		printf("ANISETTE_TEST_%s url=%s http=%d mid=%d otp=%d lu=%d rinfo=%llu\n",
		    aok ? "PASS" : "FAIL", url, ahttp, amid ? 1 : 0, aotp ? 1 : 0, alu ? 1 : 0, (unsigned long long)arinfo);
		bool all_ok = aok;
		if (rw_anisette_is_loopback_url(url)) {
			int hhttp = 0;
			char adi_plat[32];
			bool has_login_code = false;
			bool hok = probe_health_http(url, &hhttp, adi_plat, sizeof(adi_plat), &has_login_code);
			printf("ANISETTE_HEALTH_%s http=%d adi_platform=%s login_code=%s\n",
			    hok ? "PASS" : "FAIL", hhttp, adi_plat, has_login_code ? "true" : "false");
			bool sok = probe_store_amd_http(url, &shttp, &smid, &sotp);
			printf("ANISETTE_STORE_TEST_%s http=%d amd_m=%d amd=%d\n", sok ? "PASS" : "FAIL", shttp, smid ? 1 : 0, sotp ? 1 : 0);
			bool kok = probe_kbsync_http(url, &khttp, &has_kb, &kb_bytes);
			printf("ANISETTE_KBSYNC_TEST_%s http=%d bytes=%llu\n", kok ? "PASS" : "FAIL", khttp, (unsigned long long)kb_bytes);
			all_ok = all_ok && hok && sok && kok;
		}
		return all_ok ? 0 : 1;
	}
	if (strcmp(cmd, "store-compat") == 0) {
		const char *sub = (argc >= 3) ? argv[2] : "status";
		if (strcmp(sub, "on") == 0) {
			(void)mkdir(RW_APNS_TOKEN_DIR, 0755);
			int fd = open(RW_STORE_COMPAT_TMP_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644);
			if (fd < 0) return 1;
			ssize_t w = write(fd, "1\n", 2);
			(void)fchmod(fd, 0644);
			close(fd);
			if (w != 2 || rename(RW_STORE_COMPAT_TMP_PATH, RW_STORE_COMPAT_PATH) != 0) {
				unlink(RW_STORE_COMPAT_TMP_PATH);
				return 1;
			}
			printf("store-compat: on (ChipID=0x8150, high-tier capabilities)\n");
			return 0;
		}
		if (strcmp(sub, "off") == 0) {
			if (unlink(RW_STORE_COMPAT_PATH) != 0 && errno != ENOENT) return 1;
			printf("store-compat: off\n");
			return 0;
		}
		int fd = open(RW_STORE_COMPAT_PATH, O_RDONLY);
		int on = 0;
		if (fd >= 0) {
			char buf[16];
			ssize_t n = read(fd, buf, sizeof(buf) - 1);
			close(fd);
			for (ssize_t i = 0; i < n; i++) if (buf[i] == '1') { on = 1; break; }
		}
		printf("store-compat: %s\n", on ? "on" : "off");
		return 0;
	}
	if (strcmp(cmd, "apns-token") == 0) {
		return cmd_apns_token(argc, argv);
	}
	printf("Usage: warsaw_v78_ctl <status|health|anisette <local|off|url|reprovision [mac|iphone]|reprovision-store>|test-anisette [url]|store-compat <on|off|status>|apns-token <status|set <hex>|clear>>\n");
	return 2;
}
