/*
 * IPX MCP reference server — C (POSIX sockets + json-c).
 *
 * Implements the IPX MCP Tool Protocol v1:
 *   - JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
 *   - HMAC identity context "ipx-mcp-context-v1"
 *   - the shared crm_customer_lookup tool
 *
 * Build:
 *   cc -O2 -o server server.c -ljson-c
 * Run:
 *   IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8206 ./server
 *
 * SHA-256 and HMAC are implemented here on purpose so the reference has no
 * dependency beyond json-c.
 */
#define _POSIX_C_SOURCE 200809L

#include <arpa/inet.h>
#include <ctype.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <json-c/json.h>

#define SIGNATURE_VERSION "ipx-mcp-context-v1"
#define MAX_BODY_BYTES (2 * 1024 * 1024)
#define CLOCK_SKEW_SECONDS 300

#define ERR_PARSE -32700
#define ERR_INVALID_REQUEST -32600
#define ERR_METHOD_NOT_FOUND -32601
#define ERR_INVALID_PARAMS -32602
#define ERR_INTERNAL -32603
#define ERR_UNAUTHORIZED -32001
#define ERR_TOOL_NOT_FOUND -32002

#define TOOL_NAME "crm_customer_lookup"
/* The second tool of the reference chain: it consumes the output of the first
   one, which is what the orchestrator dependency handling is verified against. */
#define REPORT_TOOL_NAME "crm_customer_report"
#define AUTH_MODE_HMAC "hmac"
#define AUTH_MODE_BEARER "bearer"

/* ------------------------------------------------------------------ SHA-256 */

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    unsigned char buffer[64];
    size_t buflen;
} sha256_ctx;

static const uint32_t sha256_k[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};

#define ROTR32(value, bits) (((value) >> (bits)) | ((value) << (32 - (bits))))

static void sha256_transform(sha256_ctx *ctx, const unsigned char data[]) {
    uint32_t m[64], a, b, c, d, e, f, g, h, t1, t2;
    int i;
    for (i = 0; i < 16; i++) {
        m[i] = ((uint32_t)data[i * 4] << 24) | ((uint32_t)data[i * 4 + 1] << 16) |
               ((uint32_t)data[i * 4 + 2] << 8) | ((uint32_t)data[i * 4 + 3]);
    }
    for (; i < 64; i++) {
        uint32_t s0 = ROTR32(m[i - 15], 7) ^ ROTR32(m[i - 15], 18) ^ (m[i - 15] >> 3);
        uint32_t s1 = ROTR32(m[i - 2], 17) ^ ROTR32(m[i - 2], 19) ^ (m[i - 2] >> 10);
        m[i] = m[i - 16] + s0 + m[i - 7] + s1;
    }
    a = ctx->state[0]; b = ctx->state[1]; c = ctx->state[2]; d = ctx->state[3];
    e = ctx->state[4]; f = ctx->state[5]; g = ctx->state[6]; h = ctx->state[7];
    for (i = 0; i < 64; i++) {
        uint32_t S1 = ROTR32(e, 6) ^ ROTR32(e, 11) ^ ROTR32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t S0 = ROTR32(a, 2) ^ ROTR32(a, 13) ^ ROTR32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        t1 = h + S1 + ch + sha256_k[i] + m[i];
        t2 = S0 + maj;
        h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    ctx->state[0] += a; ctx->state[1] += b; ctx->state[2] += c; ctx->state[3] += d;
    ctx->state[4] += e; ctx->state[5] += f; ctx->state[6] += g; ctx->state[7] += h;
}

static void sha256_init(sha256_ctx *ctx) {
    ctx->state[0] = 0x6a09e667u; ctx->state[1] = 0xbb67ae85u;
    ctx->state[2] = 0x3c6ef372u; ctx->state[3] = 0xa54ff53au;
    ctx->state[4] = 0x510e527fu; ctx->state[5] = 0x9b05688cu;
    ctx->state[6] = 0x1f83d9abu; ctx->state[7] = 0x5be0cd19u;
    ctx->bitlen = 0;
    ctx->buflen = 0;
}

static void sha256_update(sha256_ctx *ctx, const unsigned char *data, size_t len) {
    size_t i;
    for (i = 0; i < len; i++) {
        ctx->buffer[ctx->buflen++] = data[i];
        if (ctx->buflen == 64) {
            sha256_transform(ctx, ctx->buffer);
            ctx->bitlen += 512;
            ctx->buflen = 0;
        }
    }
}

static void sha256_final(sha256_ctx *ctx, unsigned char hash[32]) {
    size_t i = ctx->buflen;
    ctx->bitlen += (uint64_t)ctx->buflen * 8;
    ctx->buffer[i++] = 0x80;
    if (i > 56) {
        while (i < 64) ctx->buffer[i++] = 0x00;
        sha256_transform(ctx, ctx->buffer);
        i = 0;
    }
    while (i < 56) ctx->buffer[i++] = 0x00;
    for (i = 0; i < 8; i++) ctx->buffer[56 + i] = (unsigned char)(ctx->bitlen >> (56 - 8 * i));
    sha256_transform(ctx, ctx->buffer);
    for (i = 0; i < 4; i++) {
        hash[i] = (unsigned char)(ctx->state[0] >> (24 - 8 * i));
        hash[i + 4] = (unsigned char)(ctx->state[1] >> (24 - 8 * i));
        hash[i + 8] = (unsigned char)(ctx->state[2] >> (24 - 8 * i));
        hash[i + 12] = (unsigned char)(ctx->state[3] >> (24 - 8 * i));
        hash[i + 16] = (unsigned char)(ctx->state[4] >> (24 - 8 * i));
        hash[i + 20] = (unsigned char)(ctx->state[5] >> (24 - 8 * i));
        hash[i + 24] = (unsigned char)(ctx->state[6] >> (24 - 8 * i));
        hash[i + 28] = (unsigned char)(ctx->state[7] >> (24 - 8 * i));
    }
}

static void sha256(const unsigned char *data, size_t len, unsigned char out[32]) {
    sha256_ctx ctx;
    sha256_init(&ctx);
    sha256_update(&ctx, data, len);
    sha256_final(&ctx, out);
}

static void hmac_sha256(const unsigned char *key, size_t keylen, const unsigned char *message, size_t msglen,
                         unsigned char out[32]) {
    unsigned char inner[64], outer[64], inner_hash[32];
    sha256_ctx ctx;
    int i;
    memset(inner, 0x36, sizeof(inner));
    memset(outer, 0x5c, sizeof(outer));
    if (keylen > 64) {
        sha256(key, keylen, inner_hash);
        for (i = 0; i < 32; i++) {
            inner[i] ^= inner_hash[i];
            outer[i] ^= inner_hash[i];
        }
    } else {
        for (i = 0; i < (int)keylen; i++) {
            inner[i] ^= key[i];
            outer[i] ^= key[i];
        }
    }
    sha256_init(&ctx);
    sha256_update(&ctx, inner, 64);
    sha256_update(&ctx, message, msglen);
    sha256_final(&ctx, inner_hash);
    sha256_init(&ctx);
    sha256_update(&ctx, outer, 64);
    sha256_update(&ctx, inner_hash, 32);
    sha256_final(&ctx, out);
}

static void to_hex(const unsigned char *bytes, size_t len, char *out) {
    static const char hex[] = "0123456789abcdef";
    size_t i;
    for (i = 0; i < len; i++) {
        out[i * 2] = hex[(bytes[i] >> 4) & 0xF];
        out[i * 2 + 1] = hex[bytes[i] & 0xF];
    }
    out[len * 2] = '\0';
}

/* ------------------------------------------------------------------ helpers */

struct headers {
    char *items[64];
    int count;
};

static const char *header_get(const struct headers *headers, const char *name) {
    int i;
    size_t namelen = strlen(name);
    for (i = 0; i < headers->count; i++) {
        const char *item = headers->items[i];
        if (strncasecmp(item, name, namelen) == 0 && item[namelen] == ':') {
            const char *value = item + namelen + 1;
            while (*value == ' ') value++;
            return value;
        }
    }
    return NULL;
}

static void trim_trailing(char *text) {
    size_t len = strlen(text);
    while (len > 0 && (text[len - 1] == '\r' || text[len - 1] == '\n' || text[len - 1] == ' ')) {
        text[--len] = '\0';
    }
}

static void send_json(int client, int status_code, const char *status_text, struct json_object *payload) {
    const char *text = json_object_to_json_string_ext(payload, JSON_C_TO_STRING_PLAIN);
    char header[512];
    int length = snprintf(header, sizeof(header),
                          "HTTP/1.1 %d %s\r\nContent-Type: application/json; charset=utf-8\r\n"
                          "Content-Length: %zu\r\nConnection: close\r\n\r\n",
                          status_code, status_text, strlen(text));
    write(client, header, (size_t)length);
    write(client, text, strlen(text));
}

static void send_rpc_error_status(int client, struct json_object *id, int code, const char *message,
                                   int status_code, const char *status_text) {
    struct json_object *root = json_object_new_object();
    struct json_object *error = json_object_new_object();
    json_object_object_add(root, "jsonrpc", json_object_new_string("2.0"));
    json_object_object_add(error, "code", json_object_new_int(code));
    json_object_object_add(error, "message", json_object_new_string(message));
    json_object_object_add(root, "error", error);
    if (id != NULL) json_object_object_add(root, "id", json_object_get(id));
    send_json(client, status_code, status_text, root);
    json_object_put(root);
}

static void send_rpc_error(int client, struct json_object *id, int code, const char *message) {
    send_rpc_error_status(client, id, code, message, 200, "OK");
}

/* Build the canonical context string and sign it. */
static int sign_request(const char *tenant, const char *user, const char *agent, const char *approval,
                         const char *timestamp, const char *nonce, const char *method, const char *path,
                         const unsigned char *body, size_t bodylen, char *signature_out) {
    unsigned char digest[32];
    char body_hash[65];
    char context[4096];
    unsigned char mac[32];
    const char *secret = getenv("IPX_INTERNAL_HMAC_SECRET");
    if (secret == NULL || secret[0] == '\0') return -1;
    sha256(body, bodylen, digest);
    to_hex(digest, 32, body_hash);
    snprintf(context, sizeof(context), "%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s",
             SIGNATURE_VERSION, tenant, user, agent, approval, timestamp, nonce, method, path, body_hash);
    hmac_sha256((const unsigned char *)secret, strlen(secret), (const unsigned char *)context, strlen(context), mac);
    to_hex(mac, 32, signature_out);
    return 0;
}

/* The authentication mode of this server. */
static const char *auth_mode(void) {
    const char *mode = getenv("IPX_MCP_AUTH_MODE");
    if (mode == NULL || mode[0] == '\0') return AUTH_MODE_HMAC;
    if (strcasecmp(mode, AUTH_MODE_BEARER) == 0) return AUTH_MODE_BEARER;
    if (strcasecmp(mode, AUTH_MODE_HMAC) == 0) return AUTH_MODE_HMAC;
    return "unknown";
}

/* Validate a plain bearer token, used by enterprise facing tool servers. */
static int verify_bearer(const struct headers *headers) {
    const char *expected = getenv("IPX_MCP_EXAMPLE_TOKEN");
    const char *header = header_get(headers, "Authorization");
    if (expected == NULL || expected[0] == '\0') return ERR_UNAUTHORIZED;
    if (header == NULL || strncasecmp(header, "bearer ", 7) != 0) return ERR_UNAUTHORIZED;
    const char *supplied = header + 7;
    while (*supplied == ' ') supplied++;
    size_t expected_len = strlen(expected);
    size_t supplied_len = strlen(supplied);
    while (supplied_len > 0 && (supplied[supplied_len - 1] == ' ' || supplied[supplied_len - 1] == '\r')) {
        supplied_len--;
    }
    if (expected_len != supplied_len) return ERR_UNAUTHORIZED;
    unsigned char difference = 0;
    for (size_t i = 0; i < expected_len; i++) {
        difference |= (unsigned char)(expected[i] ^ supplied[i]);
    }
    return difference == 0 ? 0 : ERR_UNAUTHORIZED;
}

/* The MCP transport requires the client to accept both content types. */
static int check_accept(const struct headers *headers) {
    const char *accept = header_get(headers, "Accept");
    if (accept == NULL) return ERR_INVALID_REQUEST;
    char lowered[512];
    size_t i = 0;
    for (; accept[i] != '\0' && i + 1 < sizeof(lowered); i++) {
        lowered[i] = (char)tolower((unsigned char)accept[i]);
    }
    lowered[i] = '\0';
    if (strstr(lowered, "application/json") == NULL || strstr(lowered, "text/event-stream") == NULL) {
        return ERR_INVALID_REQUEST;
    }
    return 0;
}

/* A protocol version the server does not implement must be refused. */
static int check_protocol_version(const struct headers *headers) {
    const char *version = header_get(headers, "MCP-Protocol-Version");
    if (version == NULL || version[0] == '\0') return 0;
    if (strcmp(version, "2025-11-25") == 0 || strcmp(version, "2025-06-18") == 0 ||
        strcmp(version, "2025-03-26") == 0) {
        return 0;
    }
    return ERR_INVALID_PARAMS;
}

static int verify_identity(const struct headers *headers, const char *method, const char *path,
                           const unsigned char *body, size_t bodylen) {
    const char *version = header_get(headers, "X-IPX-Signature-Version");
    const char *tenant = header_get(headers, "X-IPX-Tenant-ID");
    const char *user = header_get(headers, "X-IPX-User-ID");
    const char *agent = header_get(headers, "X-IPX-Agent-ID");
    const char *approval = header_get(headers, "X-IPX-Approval-ID");
    const char *timestamp = header_get(headers, "X-IPX-Timestamp");
    const char *nonce = header_get(headers, "X-IPX-Nonce");
    const char *signature = header_get(headers, "X-IPX-Signature");
    char expected[65];
    char actual[65];
    char *end = NULL;
    long long parsed;
    long long now;
    time_t raw_now = time(NULL);

    if (version == NULL || strcmp(version, SIGNATURE_VERSION) != 0) return ERR_UNAUTHORIZED;
    if (tenant == NULL || user == NULL || agent == NULL || timestamp == NULL || nonce == NULL) return ERR_UNAUTHORIZED;
    if (tenant[0] == '\0' || user[0] == '\0' || agent[0] == '\0' || timestamp[0] == '\0' || nonce[0] == '\0') {
        return ERR_UNAUTHORIZED;
    }
    if (approval == NULL) approval = "";
    parsed = strtoll(timestamp, &end, 10);
    if (end == timestamp || *end != '\0') return ERR_UNAUTHORIZED;
    now = (long long)raw_now;
    if (now - parsed > CLOCK_SKEW_SECONDS || parsed - now > CLOCK_SKEW_SECONDS) return ERR_UNAUTHORIZED;
    if (sign_request(tenant, user, agent, approval, timestamp, nonce, method, path, body, bodylen, expected) != 0) {
        return ERR_UNAUTHORIZED;
    }
    snprintf(actual, sizeof(actual), "%s", signature == NULL ? "" : signature);
    trim_trailing(actual);
    for (char *p = actual; *p; p++) *p = (char)tolower((unsigned char)*p);
    if (strlen(expected) != strlen(actual)) return ERR_UNAUTHORIZED;
    if (memcmp(expected, actual, strlen(expected)) != 0) return ERR_UNAUTHORIZED;
    return 0;
}

static struct json_object *build_tool_schema(void) {
    struct json_object *schema = json_object_new_object();
    struct json_object *properties = json_object_new_object();
    struct json_object *customer_id = json_object_new_object();
    struct json_object *required = json_object_new_array();
    json_object_object_add(customer_id, "type", json_object_new_string("string"));
    json_object_object_add(properties, "customer_id", customer_id);
    json_object_object_add(schema, "type", json_object_new_string("object"));
    json_object_object_add(schema, "properties", properties);
    json_object_array_add(required, json_object_new_string("customer_id"));
    json_object_object_add(schema, "required", required);
    json_object_object_add(schema, "additionalProperties", json_object_new_boolean(0));
    return schema;
}

static struct json_object *build_report_tool_schema(void) {
    struct json_object *schema = json_object_new_object();
    struct json_object *properties = json_object_new_object();
    json_object_object_add(properties, "customer_id",
        json_object_new_object());
    json_object_object_add(json_object_object_get(properties, "customer_id"), "type", json_object_new_string("string"));
    json_object_object_add(properties, "level", json_object_new_object());
    json_object_object_add(json_object_object_get(properties, "level"), "type", json_object_new_string("string"));
    json_object_object_add(schema, "type", json_object_new_string("object"));
    json_object_object_add(schema, "properties", properties);
    struct json_object *required = json_object_new_array();
    json_object_array_add(required, json_object_new_string("customer_id"));
    json_object_array_add(required, json_object_new_string("level"));
    json_object_object_add(schema, "required", required);
    json_object_object_add(schema, "additionalProperties", json_object_new_boolean(0));
    return schema;
}

static struct json_object *build_report(struct json_object *arguments, char *error, size_t errorlen) {
    if (arguments == NULL || !json_object_is_type(arguments, json_type_object)) {
        snprintf(error, errorlen, "arguments must be an object");
        return NULL;
    }
    const char *required[] = {"customer_id", "level"};
    for (int i = 0; i < 2; i++) {
        if (!json_object_object_get_ex(arguments, required[i], NULL)) {
            snprintf(error, errorlen, "missing required argument: %s", required[i]);
            return NULL;
        }
    }
    {
        struct json_object_iterator it = json_object_iter_begin(arguments);
        struct json_object_iterator end = json_object_iter_end(arguments);
        while (!json_object_iter_equal(&it, &end)) {
            const char *key = json_object_iter_peek_name(&it);
            if (strcmp(key, "customer_id") != 0 && strcmp(key, "level") != 0) {
                snprintf(error, errorlen, "unexpected argument: %s", key);
                json_object_put(NULL);
                return NULL;
            }
            json_object_iter_next(&it);
        }
    }
    struct json_object *level_obj = NULL;
    json_object_object_get_ex(arguments, "level", &level_obj);
    if (!json_object_is_type(level_obj, json_type_string)) {
        snprintf(error, errorlen, "argument level must be a string");
        return NULL;
    }
    const char *level = json_object_get_string(level_obj);
    if (strcmp(level, "VIP") != 0 && strcmp(level, "NORMAL") != 0 && strcmp(level, "UNKNOWN") != 0) {
        snprintf(error, errorlen, "level must be VIP, NORMAL or UNKNOWN");
        return NULL;
    }
    struct json_object *customer_obj = NULL;
    json_object_object_get_ex(arguments, "customer_id", &customer_obj);
    const char *customer_id = json_object_get_string(customer_obj);
    struct json_object *record = json_object_new_object();
    char summary[256];
    snprintf(summary, sizeof(summary), "客户 %s 等级 %s，经营分析报告已生成", customer_id, level);
    json_object_object_add(record, "customer_id", json_object_new_string(customer_id));
    json_object_object_add(record, "level", json_object_new_string(level));
    json_object_object_add(record, "report", json_object_new_string(summary));
    return record;
}

static struct json_object *lookup_customer(struct json_object *arguments, char *error, size_t errorlen) {
    struct json_object *customer_id = NULL;
    const char *value;
    struct json_object *record = json_object_new_object();
    if (arguments == NULL || !json_object_is_type(arguments, json_type_object)) {
        snprintf(error, errorlen, "arguments must be an object");
        json_object_put(record);
        return NULL;
    }
    if (!json_object_object_get_ex(arguments, "customer_id", &customer_id)) {
        snprintf(error, errorlen, "missing required argument: customer_id");
        json_object_put(record);
        return NULL;
    }
    {
        struct json_object_iterator it = json_object_iter_begin(arguments);
        struct json_object_iterator end = json_object_iter_end(arguments);
        while (!json_object_iter_equal(&it, &end)) {
            if (strcmp(json_object_iter_peek_name(&it), "customer_id") != 0) {
                snprintf(error, errorlen, "unexpected argument: %s", json_object_iter_peek_name(&it));
                json_object_put(record);
                return NULL;
            }
            json_object_iter_next(&it);
        }
    }
    if (!json_object_is_type(customer_id, json_type_string)) {
        snprintf(error, errorlen, "argument customer_id must be a string");
        json_object_put(record);
        return NULL;
    }
    value = json_object_get_string(customer_id);
    while (*value == ' ') value++;
    if (*value == '\0') {
        snprintf(error, errorlen, "customer_id must not be blank");
        json_object_put(record);
        return NULL;
    }
    json_object_object_add(record, "customer_id", json_object_new_string(value));
    if (strcmp(value, "C-10086") == 0) {
        json_object_object_add(record, "name", json_object_new_string("张三"));
        json_object_object_add(record, "level", json_object_new_string("VIP"));
    } else if (strcmp(value, "C-10087") == 0) {
        json_object_object_add(record, "name", json_object_new_string("李四"));
        json_object_object_add(record, "level", json_object_new_string("NORMAL"));
    } else {
        json_object_object_add(record, "name", json_object_new_string("未知客户"));
        json_object_object_add(record, "level", json_object_new_string("UNKNOWN"));
    }
    return record;
}

static struct json_object *handle_rpc(struct json_object *message, char *error, size_t errorlen, int *code) {
    struct json_object *result = NULL;
    struct json_object *method_obj = NULL;
    struct json_object *params = NULL;
    struct json_object *requested = NULL;
    const char *method;
    *code = ERR_INTERNAL;

    if (!json_object_is_type(message, json_type_object) ||
        !json_object_object_get_ex(message, "method", &method_obj) ||
        !json_object_is_type(method_obj, json_type_string)) {
        *code = ERR_INVALID_REQUEST;
        snprintf(error, errorlen, "invalid JSON-RPC envelope");
        return NULL;
    }
    method = json_object_get_string(method_obj);
    if (!json_object_object_get_ex(message, "params", &params)) params = NULL;

    if (strcmp(method, "initialize") == 0) {
        const char *version = "2025-11-25";
        if (params != NULL && json_object_object_get_ex(params, "protocolVersion", &requested) &&
            json_object_is_type(requested, json_type_string)) {
            version = json_object_get_string(requested);
        }
        if (strcmp(version, "2025-11-25") != 0 && strcmp(version, "2025-06-18") != 0 &&
            strcmp(version, "2025-03-26") != 0) {
            *code = ERR_INVALID_PARAMS;
            snprintf(error, errorlen, "unsupported MCP protocol version");
            return NULL;
        }
        result = json_object_new_object();
        json_object_object_add(result, "protocolVersion", json_object_new_string(version));
        {
            struct json_object *capabilities = json_object_new_object();
            struct json_object *tools = json_object_new_object();
            struct json_object *server_info = json_object_new_object();
            json_object_object_add(tools, "listChanged", json_object_new_boolean(0));
            json_object_object_add(capabilities, "tools", tools);
            json_object_object_add(result, "capabilities", capabilities);
            json_object_object_add(server_info, "name", json_object_new_string("ipx-mcp-reference-c"));
            json_object_object_add(server_info, "version", json_object_new_string("1.0.0"));
            json_object_object_add(result, "serverInfo", server_info);
        }
        *code = 0;
        return result;
    }
    if (strcmp(method, "ping") == 0) {
        *code = 0;
        return json_object_new_object();
    }
    if (strcmp(method, "tools/list") == 0) {
        struct json_object *tools = json_object_new_array();
        struct json_object *tool = json_object_new_object();
        json_object_object_add(tool, "name", json_object_new_string(TOOL_NAME));
        json_object_object_add(tool, "description", json_object_new_string("查询企业 CRM 客户信息"));
        json_object_object_add(tool, "inputSchema", build_tool_schema());
        json_object_array_add(tools, tool);
        struct json_object *report_tool = json_object_new_object();
        json_object_object_add(report_tool, "name", json_object_new_string(REPORT_TOOL_NAME));
        json_object_object_add(report_tool, "description", json_object_new_string("根据客户等级生成经营分析报告"));
        json_object_object_add(report_tool, "inputSchema", build_report_tool_schema());
        json_object_array_add(tools, report_tool);
        result = json_object_new_object();
        json_object_object_add(result, "tools", tools);
        *code = 0;
        return result;
    }
    if (strcmp(method, "tools/call") == 0) {
        struct json_object *name_obj = NULL;
        struct json_object *arguments = NULL;
        struct json_object *record;
        struct json_object *content;
        struct json_object *entry;
        char summary[256];
        if (params == NULL || !json_object_object_get_ex(params, "name", &name_obj)) {
            *code = ERR_TOOL_NOT_FOUND;
            snprintf(error, errorlen, "unknown tool: ");
            return NULL;
        }
        if (strcmp(json_object_get_string(name_obj), TOOL_NAME) != 0 &&
            strcmp(json_object_get_string(name_obj), REPORT_TOOL_NAME) != 0) {
            *code = ERR_TOOL_NOT_FOUND;
            snprintf(error, errorlen, "unknown tool: %s", json_object_get_string(name_obj));
            return NULL;
        }
        if (!json_object_object_get_ex(params, "arguments", &arguments)) arguments = NULL;
        if (strcmp(json_object_get_string(name_obj), REPORT_TOOL_NAME) == 0) {
            record = build_report(arguments, error, errorlen);
            if (record == NULL) {
                *code = ERR_INVALID_PARAMS;
                return NULL;
            }
            result = json_object_new_object();
            content = json_object_new_array();
            entry = json_object_new_object();
            json_object_object_add(entry, "type", json_object_new_string("text"));
            json_object_object_add(entry, "text", json_object_new_string(json_object_get_string(json_object_object_get(record, "report"))));
            json_object_array_add(content, entry);
            json_object_object_add(result, "content", content);
            json_object_object_add(result, "structuredContent", record);
            json_object_object_add(result, "isError", json_object_new_boolean(0));
            *code = 0;
            return result;
        }
        record = lookup_customer(arguments, error, errorlen);
        if (record == NULL) {
            *code = ERR_INVALID_PARAMS;
            return NULL;
        }
        snprintf(summary, sizeof(summary), "客户 %s 姓名 %s 等级 %s", json_object_get_string(json_object_object_get(record, "customer_id")),
                 json_object_get_string(json_object_object_get(record, "name")),
                 json_object_get_string(json_object_object_get(record, "level")));
        result = json_object_new_object();
        content = json_object_new_array();
        entry = json_object_new_object();
        json_object_object_add(entry, "type", json_object_new_string("text"));
        json_object_object_add(entry, "text", json_object_new_string(summary));
        json_object_array_add(content, entry);
        json_object_object_add(result, "content", content);
        json_object_object_add(result, "structuredContent", record);
        json_object_object_add(result, "isError", json_object_new_boolean(0));
        *code = 0;
        return result;
    }
    *code = ERR_METHOD_NOT_FOUND;
    snprintf(error, errorlen, "unknown method: %s", method);
    return NULL;
}

int main(void) {
    int server_fd, client_fd, port = 8206;
    struct sockaddr_in address;
    const char *port_env = getenv("IPX_MCP_PORT");
    if (port_env != NULL && port_env[0] != '\0') port = atoi(port_env);
    signal(SIGPIPE, SIG_IGN);

    server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd < 0) { perror("socket"); return 1; }
    int reuse = 1;
    setsockopt(server_fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
    address.sin_port = htons((uint16_t)port);
    if (bind(server_fd, (struct sockaddr *)&address, sizeof(address)) < 0) { perror("bind"); return 1; }
    if (listen(server_fd, 32) < 0) { perror("listen"); return 1; }
    fprintf(stderr, "ipx-mcp-reference-c listening on 127.0.0.1:%d\n", port);

    for (;;) {
        char buffer[16384];
        char request_line[4096];
        char *cursor;
        struct headers headers = {0};
        char method[16] = {0};
        char path[2048] = {0};
        size_t header_bytes = 0;
        size_t content_length = 0;
        unsigned char *body = NULL;
        struct json_object *message = NULL;
        char error[512] = {0};
        int code = 0;

        client_fd = accept(server_fd, NULL, NULL);
        if (client_fd < 0) continue;

        /* Read headers. */
        cursor = buffer;
        while (header_bytes + 1 < sizeof(buffer)) {
            ssize_t read_bytes = recv(client_fd, cursor, 1, 0);
            if (read_bytes <= 0) break;
            if (*cursor == '\n') {
                *cursor = '\0';
                if (header_bytes > 0 && buffer[header_bytes - 1] == '\r') buffer[header_bytes - 1] = '\0';
                if (strcmp(buffer, "") == 0) break; /* end of headers */
                if (headers.count < 64) headers.items[headers.count++] = strdup(buffer);
                header_bytes = 0;
                cursor = buffer;
                continue;
            }
            header_bytes++;
            cursor++;
        }

        if (header_bytes > 0 && headers.count < 64) {
            *cursor = '\0';
            headers.items[headers.count++] = strdup(buffer);
        }
        /* The request line was the first stored header line. */
        if (headers.count == 0) { close(client_fd); continue; }
        snprintf(request_line, sizeof(request_line), "%s", headers.items[0]);
        headers.items[0] = headers.items[headers.count - 1];
        headers.count--;
        {
            char *space = strchr(request_line, ' ');
            if (space != NULL) {
                *space = '\0';
                snprintf(method, sizeof(method), "%s", request_line);
                snprintf(path, sizeof(path), "%s", space + 1);
                {
                    char *space2 = strchr(path, ' ');
                    if (space2 != NULL) *space2 = '\0';
                }
            }
        }
        {
            const char *length_header = header_get(&headers, "Content-Length");
            if (length_header != NULL) content_length = (size_t)strtoul(length_header, NULL, 10);
        }
        if (content_length > MAX_BODY_BYTES) {
            send_json(client_fd, 413, "Payload Too Large", json_object_new_object());
            close(client_fd);
            continue;
        }
        body = (unsigned char *)malloc(content_length + 1);
        if (body == NULL) { close(client_fd); continue; }
        {
            size_t received = 0;
            while (received < content_length) {
                ssize_t read_bytes = recv(client_fd, body + received, content_length - received, 0);
                if (read_bytes <= 0) break;
                received += (size_t)read_bytes;
            }
            content_length = received;
            body[content_length] = '\0';
        }

        if (strcmp(method, "GET") == 0 && strcmp(path, "/health") == 0) {
            struct json_object *health = json_object_new_object();
            json_object_object_add(health, "status", json_object_new_string("ok"));
            json_object_object_add(health, "service", json_object_new_string("ipx-mcp-reference-c"));
            json_object_object_add(health, "protocol", json_object_new_string(SIGNATURE_VERSION));
            json_object_object_add(health, "auth_mode", json_object_new_string(auth_mode()));
            json_object_object_add(health, "timestamp", json_object_new_int((int64_t)time(NULL)));
            send_json(client_fd, 200, "OK", health);
            json_object_put(health);
            goto cleanup;
        }
        if (strcmp(method, "POST") != 0 || strcmp(path, "/mcp") != 0) {
            send_json(client_fd, 404, "Not Found", json_object_new_object());
            goto cleanup;
        }
        {
            const char *secret = getenv("IPX_INTERNAL_HMAC_SECRET");
            if (strcmp(auth_mode(), AUTH_MODE_HMAC) == 0 && (secret == NULL || secret[0] == '\0')) {
                send_rpc_error(client_fd, NULL, ERR_INTERNAL, "IPX_INTERNAL_HMAC_SECRET is not configured");
                goto cleanup;
            }
        }
        {
            int accept_code = check_accept(&headers);
            if (accept_code != 0) {
                send_rpc_error_status(client_fd, NULL, accept_code,
                                      "Accept must include application/json and text/event-stream", 406,
                                      "Not Acceptable");
                goto cleanup;
            }
        }
        {
            int version_code = check_protocol_version(&headers);
            if (version_code != 0) {
                send_rpc_error(client_fd, NULL, version_code, "unsupported MCP protocol version");
                goto cleanup;
            }
        }
        {
            const char *mode = auth_mode();
            int verified = 0;
            if (strcmp(mode, AUTH_MODE_BEARER) == 0) {
                verified = verify_bearer(&headers);
            } else if (strcmp(mode, AUTH_MODE_HMAC) == 0) {
                verified = verify_identity(&headers, method, path, body, content_length);
            } else {
                verified = ERR_UNAUTHORIZED;
            }
            if (verified != 0) {
                send_rpc_error(client_fd, NULL, ERR_UNAUTHORIZED,
                               strcmp(mode, AUTH_MODE_BEARER) == 0 ? "invalid bearer token"
                                                                    : "invalid internal signature");
                goto cleanup;
            }
        }
        message = json_tokener_parse((const char *)body);
        if (message == NULL) {
            send_rpc_error(client_fd, NULL, ERR_PARSE, "request body is not valid JSON");
            goto cleanup;
        }
        {
            struct json_object *method_obj = NULL;
            if (json_object_object_get_ex(message, "method", &method_obj) &&
                json_object_is_type(method_obj, json_type_string) &&
                strncmp(json_object_get_string(method_obj), "notifications/", 14) == 0) {
                const char *ack = "HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                write(client_fd, ack, strlen(ack));
                goto cleanup;
            }
        }
        {
            struct json_object *id_obj = NULL;
            struct json_object *result = handle_rpc(message, error, sizeof(error), &code);
            if (result == NULL) {
                if (!json_object_object_get_ex(message, "id", &id_obj)) id_obj = NULL;
                send_rpc_error(client_fd, id_obj, code, error);
            } else {
                struct json_object *root = json_object_new_object();
                struct json_object *id_copy = NULL;
                json_object_object_add(root, "jsonrpc", json_object_new_string("2.0"));
                if (json_object_object_get_ex(message, "id", &id_copy)) {
                    json_object_object_add(root, "id", json_object_get(id_copy));
                } else {
                    json_object_object_add(root, "id", json_object_new_null());
                }
                json_object_object_add(root, "result", result);
                send_json(client_fd, 200, "OK", root);
                json_object_put(root);
            }
        }
    cleanup:
        if (message != NULL) json_object_put(message);
        free(body);
        {
            int i;
            for (i = 0; i < headers.count; i++) free(headers.items[i]);
        }
        close(client_fd);
    }
    return 0;
}
