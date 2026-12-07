// IPX MCP reference server — C++20 (POSIX sockets + json-c).
//
// Implements the IPX MCP Tool Protocol v1:
//   - JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
//   - HMAC identity context "ipx-mcp-context-v1"
//   - the shared crm_customer_lookup tool
//
// Build:
//   c++ -std=c++20 -O2 -o server server.cpp $(pkg-config --cflags --libs json-c)
// Run:
//   IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8207 ./server
//
// The point of this example is that a C++ service can join the IPX tool
// ecosystem with the same protocol and the same identity semantics as every
// other language: only the tool body is language specific.

#include <arpa/inet.h>
#include <netinet/in.h>
#include <signal.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <map>
#include <string>
#include <string_view>
#include <vector>

#include <json-c/json.h>

namespace {

constexpr std::string_view kSignatureVersion = "ipx-mcp-context-v1";
constexpr std::size_t kMaxBodyBytes = 2 * 1024 * 1024;
constexpr long long kClockSkewSeconds = 300;

constexpr int kErrParse = -32700;
constexpr int kErrInvalidRequest = -32600;
constexpr int kErrMethodNotFound = -32601;
constexpr int kErrInvalidParams = -32602;
constexpr int kErrInternal = -32603;
constexpr int kErrUnauthorized = -32001;
constexpr int kErrToolNotFound = -32002;

constexpr std::string_view kToolName = "crm_customer_lookup";
// The second tool of the reference chain: it consumes the output of the first
// one, which is what the orchestrator dependency handling is verified against.
constexpr std::string_view kReportToolName = "crm_customer_report";
constexpr std::string_view kAuthModeHmac = "hmac";
constexpr std::string_view kAuthModeBearer = "bearer";

// ---------------------------------------------------------------- SHA-256

class Sha256 {
 public:
  Sha256() { reset(); }

  void reset() {
    state_ = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
              0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    bit_length_ = 0;
    buffer_.clear();
  }

  void update(const unsigned char* data, std::size_t length) {
    for (std::size_t i = 0; i < length; ++i) {
      buffer_.push_back(data[i]);
      if (buffer_.size() == 64) {
        transform(buffer_.data());
        bit_length_ += 512;
        buffer_.clear();
      }
    }
  }

  std::array<unsigned char, 32> final() {
    bit_length_ += static_cast<std::uint64_t>(buffer_.size()) * 8;
    buffer_.push_back(0x80);
    while (buffer_.size() > 56) {
      buffer_.push_back(0x00);
      if (buffer_.size() == 64) {
        transform(buffer_.data());
        buffer_.clear();
      }
    }
    while (buffer_.size() < 56) buffer_.push_back(0x00);
    for (int i = 0; i < 8; ++i) {
      buffer_.push_back(static_cast<unsigned char>(bit_length_ >> (56 - 8 * i)));
    }
    transform(buffer_.data());

    std::array<unsigned char, 32> digest{};
    for (int i = 0; i < 4; ++i) {
      digest[i] = static_cast<unsigned char>(state_[0] >> (24 - 8 * i));
      digest[i + 4] = static_cast<unsigned char>(state_[1] >> (24 - 8 * i));
      digest[i + 8] = static_cast<unsigned char>(state_[2] >> (24 - 8 * i));
      digest[i + 12] = static_cast<unsigned char>(state_[3] >> (24 - 8 * i));
      digest[i + 16] = static_cast<unsigned char>(state_[4] >> (24 - 8 * i));
      digest[i + 20] = static_cast<unsigned char>(state_[5] >> (24 - 8 * i));
      digest[i + 24] = static_cast<unsigned char>(state_[6] >> (24 - 8 * i));
      digest[i + 28] = static_cast<unsigned char>(state_[7] >> (24 - 8 * i));
    }
    return digest;
  }

 private:
  static std::uint32_t rotr(std::uint32_t value, int bits) {
    return (value >> bits) | (value << (32 - bits));
  }

  void transform(const unsigned char* chunk) {
    static constexpr std::uint32_t k[64] = {
        0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u,
        0xab1c5ed5u, 0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu,
        0x9bdc06a7u, 0xc19bf174u, 0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu,
        0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau, 0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
        0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u, 0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu,
        0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u, 0xa2bfe8a1u, 0xa81a664bu,
        0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u, 0x19a4c116u,
        0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
        0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u,
        0xc67178f2u};

    std::uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
      w[i] = (static_cast<std::uint32_t>(chunk[i * 4]) << 24) |
             (static_cast<std::uint32_t>(chunk[i * 4 + 1]) << 16) |
             (static_cast<std::uint32_t>(chunk[i * 4 + 2]) << 8) |
             static_cast<std::uint32_t>(chunk[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
      std::uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      std::uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    std::uint32_t a = state_[0], b = state_[1], c = state_[2], d = state_[3];
    std::uint32_t e = state_[4], f = state_[5], g = state_[6], h = state_[7];
    for (int i = 0; i < 64; ++i) {
      std::uint32_t s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      std::uint32_t ch = (e & f) ^ (~e & g);
      std::uint32_t s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
      std::uint32_t t1 = h + s1 + ch + k[i] + w[i];
      std::uint32_t t2 = s0 + maj;
      h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    state_[0] += a; state_[1] += b; state_[2] += c; state_[3] += d;
    state_[4] += e; state_[5] += f; state_[6] += g; state_[7] += h;
  }

  std::array<std::uint32_t, 8> state_{};
  std::uint64_t bit_length_ = 0;
  std::vector<unsigned char> buffer_;
};

std::string toHex(const unsigned char* bytes, std::size_t length) {
  static constexpr char kHex[] = "0123456789abcdef";
  std::string out;
  out.reserve(length * 2);
  for (std::size_t i = 0; i < length; ++i) {
    out.push_back(kHex[(bytes[i] >> 4) & 0xF]);
    out.push_back(kHex[bytes[i] & 0xF]);
  }
  return out;
}

std::string hmacSha256(std::string_view secret, std::string_view message) {
  std::array<unsigned char, 64> inner{};
  std::array<unsigned char, 64> outer{};
  inner.fill(0x36);
  outer.fill(0x5c);

  std::vector<unsigned char> key(secret.begin(), secret.end());
  if (key.size() > 64) {
    Sha256 hasher;
    hasher.update(key.data(), key.size());
    const auto digest = hasher.final();
    for (std::size_t i = 0; i < 32; ++i) {
      inner[i] ^= digest[i];
      outer[i] ^= digest[i];
    }
  } else {
    for (std::size_t i = 0; i < key.size(); ++i) {
      inner[i] ^= key[i];
      outer[i] ^= key[i];
    }
  }

  Sha256 inner_hasher;
  inner_hasher.update(inner.data(), inner.size());
  inner_hasher.update(reinterpret_cast<const unsigned char*>(message.data()), message.size());
  const auto inner_digest = inner_hasher.final();

  Sha256 outer_hasher;
  outer_hasher.update(outer.data(), outer.size());
  outer_hasher.update(inner_digest.data(), inner_digest.size());
  return toHex(outer_hasher.final().data(), 32);
}

// ---------------------------------------------------------------- helpers

struct Request {
  std::string method;
  std::string path;
  std::map<std::string, std::string> headers;  // lower-cased keys
  std::string body;
};

std::string trim(std::string value) {
  const auto not_space = [](unsigned char c) { return !std::isspace(c); };
  value.erase(value.begin(), std::find_if(value.begin(), value.end(), not_space));
  value.erase(std::find_if(value.rbegin(), value.rend(), not_space).base(), value.end());
  return value;
}

std::string canonicalContext(const Request& request, const std::string& tenant, const std::string& user,
                             const std::string& agent, const std::string& approval,
                             const std::string& timestamp, const std::string& nonce) {
  Sha256 hasher;
  hasher.update(reinterpret_cast<const unsigned char*>(request.body.data()), request.body.size());
  const auto body_hash = toHex(hasher.final().data(), 32);

  std::string context{kSignatureVersion};
  context += '\n'; context += tenant;
  context += '\n'; context += user;
  context += '\n'; context += agent;
  context += '\n'; context += approval;
  context += '\n'; context += timestamp;
  context += '\n'; context += nonce;
  context += '\n';
  for (char c : request.method) context += static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
  context += '\n'; context += request.path;
  context += '\n'; context += body_hash;
  return context;
}

/// The authentication mode of this server.
std::string_view authMode() {
  const char* mode = std::getenv("IPX_MCP_AUTH_MODE");
  if (mode == nullptr || mode[0] == '\0') return kAuthModeHmac;
  std::string lowered(mode);
  for (char& c : lowered) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  if (lowered == kAuthModeBearer) return kAuthModeBearer;
  if (lowered == kAuthModeHmac) return kAuthModeHmac;
  return "unknown";
}

/// Validate a plain bearer token, used by enterprise facing tool servers.
bool verifyBearer(const Request& request) {
  const char* expected = std::getenv("IPX_MCP_EXAMPLE_TOKEN");
  if (expected == nullptr || expected[0] == '\0') return false;
  const auto it = request.headers.find("authorization");
  if (it == request.headers.end()) return false;
  const std::string header = it->second;
  if (header.size() < 7) return false;
  for (std::size_t i = 0; i < 7; ++i) {
    if (static_cast<char>(std::tolower(static_cast<unsigned char>(header[i]))) != "bearer "[i]) return false;
  }
  std::string supplied = trim(header.substr(7));
  const std::string expected_value(expected);
  if (supplied.size() != expected_value.size()) return false;
  unsigned char difference = 0;
  for (std::size_t i = 0; i < supplied.size(); ++i) {
    difference |= static_cast<unsigned char>(supplied[i] ^ expected_value[i]);
  }
  return difference == 0;
}

/// The MCP transport requires the client to accept both content types.
bool checkAccept(const Request& request) {
  const auto it = request.headers.find("accept");
  if (it == request.headers.end()) return false;
  const std::string accept = it->second;
  return accept.find("application/json") != std::string::npos &&
         accept.find("text/event-stream") != std::string::npos;
}

/// A protocol version the server does not implement must be refused.
bool checkProtocolVersion(const Request& request) {
  const auto it = request.headers.find("mcp-protocol-version");
  if (it == request.headers.end() || it->second.empty()) return true;
  const std::string& version = it->second;
  return version == "2025-11-25" || version == "2025-06-18" || version == "2025-03-26";
}

bool verifyIdentity(const Request& request) {
  const auto get = [&request](const char* name) -> std::string {
    const auto it = request.headers.find(name);
    return it == request.headers.end() ? std::string{} : it->second;
  };
  if (get("x-ipx-signature-version") != kSignatureVersion) return false;
  const std::string tenant = get("x-ipx-tenant-id");
  const std::string user = get("x-ipx-user-id");
  const std::string agent = get("x-ipx-agent-id");
  const std::string approval = get("x-ipx-approval-id");
  const std::string timestamp = get("x-ipx-timestamp");
  const std::string nonce = get("x-ipx-nonce");
  const std::string signature = get("x-ipx-signature");

  for (const std::string* value : {&tenant, &user, &agent, &timestamp, &nonce}) {
    if (trim(*value).empty()) return false;
  }
  if (signature.empty()) return false;

  char* end = nullptr;
  const long long parsed = std::strtoll(timestamp.c_str(), &end, 10);
  if (end == timestamp.c_str() || *end != '\0') return false;
  const long long now = static_cast<long long>(std::time(nullptr));
  if (now - parsed > kClockSkewSeconds || parsed - now > kClockSkewSeconds) return false;

  const char* secret = std::getenv("IPX_INTERNAL_HMAC_SECRET");
  if (secret == nullptr || secret[0] == '\0') return false;

  const std::string expected = hmacSha256(secret, canonicalContext(request, tenant, user, agent, approval, timestamp, nonce));
  std::string provided = trim(signature);
  for (char& c : provided) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  if (provided.size() != expected.size()) return false;
  return std::memcmp(provided.data(), expected.data(), expected.size()) == 0;
}

void sendJson(int client, int status_code, const char* status_text, json_object* payload) {
  const char* text = json_object_to_json_string_ext(payload, JSON_C_TO_STRING_PLAIN);
  char header[512];
  const int length = std::snprintf(header, sizeof(header),
                                   "HTTP/1.1 %d %s\r\nContent-Type: application/json; charset=utf-8\r\n"
                                   "Content-Length: %zu\r\nConnection: close\r\n\r\n",
                                   status_code, status_text, std::strlen(text));
  (void)!write(client, header, static_cast<std::size_t>(length));
  (void)!write(client, text, std::strlen(text));
}

void sendRpcErrorStatus(int client, json_object* id, int code, const std::string& message, int status_code,
                        const char* status_text) {
  json_object* root = json_object_new_object();
  json_object* error = json_object_new_object();
  json_object_object_add(root, "jsonrpc", json_object_new_string("2.0"));
  json_object_object_add(error, "code", json_object_new_int(code));
  json_object_object_add(error, "message", json_object_new_string(message.c_str()));
  json_object_object_add(root, "error", error);
  if (id != nullptr) json_object_object_add(root, "id", json_object_get(id));
  sendJson(client, status_code, status_text, root);
  json_object_put(root);
}

void sendRpcError(int client, json_object* id, int code, const std::string& message) {
  sendRpcErrorStatus(client, id, code, message, 200, "OK");
}

json_object* buildToolSchema() {
  json_object* schema = json_object_new_object();
  json_object* properties = json_object_new_object();
  json_object* customer_id = json_object_new_object();
  json_object_object_add(customer_id, "type", json_object_new_string("string"));
  json_object_object_add(properties, "customer_id", customer_id);
  json_object_object_add(schema, "type", json_object_new_string("object"));
  json_object_object_add(schema, "properties", properties);
  json_object* required = json_object_new_array();
  json_object_array_add(required, json_object_new_string("customer_id"));
  json_object_object_add(schema, "required", required);
  json_object_object_add(schema, "additionalProperties", json_object_new_boolean(0));
  return schema;
}

json_object* reportToolSchema() {
  json_object* schema = json_object_new_object();
  json_object* properties = json_object_new_object();
  json_object_object_add(properties, "customer_id", json_object_new_object());
  json_object_object_add(json_object_object_get(properties, "customer_id"), "type", json_object_new_string("string"));
  json_object_object_add(properties, "level", json_object_new_object());
  json_object_object_add(json_object_object_get(properties, "level"), "type", json_object_new_string("string"));
  json_object_object_add(schema, "type", json_object_new_string("object"));
  json_object_object_add(schema, "properties", properties);
  json_object* required = json_object_new_array();
  json_object_array_add(required, json_object_new_string("customer_id"));
  json_object_array_add(required, json_object_new_string("level"));
  json_object_object_add(schema, "required", required);
  json_object_object_add(schema, "additionalProperties", json_object_new_boolean(0));
  return schema;
}

json_object* buildReport(json_object* arguments, std::string& error) {
  if (arguments == nullptr || !json_object_is_type(arguments, json_type_object)) {
    error = "arguments must be an object";
    return nullptr;
  }
  for (const char* required : {"customer_id", "level"}) {
    json_object* value = nullptr;
    if (!json_object_object_get_ex(arguments, required, &value)) {
      error = std::string("missing required argument: ") + required;
      return nullptr;
    }
  }
  json_object_object_foreach(arguments, key, value) {
    if (std::strcmp(key, "customer_id") != 0 && std::strcmp(key, "level") != 0) {
      error = std::string("unexpected argument: ") + key;
      return nullptr;
    }
  }
  json_object* level_obj = nullptr;
  json_object_object_get_ex(arguments, "level", &level_obj);
  if (!json_object_is_type(level_obj, json_type_string)) {
    error = "argument level must be a string";
    return nullptr;
  }
  const std::string level = json_object_get_string(level_obj);
  if (level != "VIP" && level != "NORMAL" && level != "UNKNOWN") {
    error = "level must be VIP, NORMAL or UNKNOWN";
    return nullptr;
  }
  json_object* customer_obj = nullptr;
  json_object_object_get_ex(arguments, "customer_id", &customer_obj);
  const std::string customer_id = json_object_get_string(customer_obj);
  json_object* record = json_object_new_object();
  char summary[256] = {0};
  std::snprintf(summary, sizeof(summary), "客户 %s 等级 %s，经营分析报告已生成", customer_id.c_str(), level.c_str());
  json_object_object_add(record, "customer_id", json_object_new_string(customer_id.c_str()));
  json_object_object_add(record, "level", json_object_new_string(level.c_str()));
  json_object_object_add(record, "report", json_object_new_string(summary));
  return record;
}

json_object* lookupCustomer(json_object* arguments, std::string& error) {
  if (arguments == nullptr || !json_object_is_type(arguments, json_type_object)) {
    error = "arguments must be an object";
    return nullptr;
  }
  json_object* customer_id = nullptr;
  if (!json_object_object_get_ex(arguments, "customer_id", &customer_id)) {
    error = "missing required argument: customer_id";
    return nullptr;
  }
  json_object_object_foreach(arguments, key, value) {
    if (std::strcmp(key, "customer_id") != 0) {
      error = std::string("unexpected argument: ") + key;
      return nullptr;
    }
  }
  if (!json_object_is_type(customer_id, json_type_string)) {
    error = "argument customer_id must be a string";
    return nullptr;
  }
  const std::string id = trim(json_object_get_string(customer_id));
  if (id.empty()) {
    error = "customer_id must not be blank";
    return nullptr;
  }

  json_object* record = json_object_new_object();
  json_object_object_add(record, "customer_id", json_object_new_string(id.c_str()));
  if (id == "C-10086") {
    json_object_object_add(record, "name", json_object_new_string("张三"));
    json_object_object_add(record, "level", json_object_new_string("VIP"));
  } else if (id == "C-10087") {
    json_object_object_add(record, "name", json_object_new_string("李四"));
    json_object_object_add(record, "level", json_object_new_string("NORMAL"));
  } else {
    json_object_object_add(record, "name", json_object_new_string("未知客户"));
    json_object_object_add(record, "level", json_object_new_string("UNKNOWN"));
  }
  return record;
}

json_object* handleRpc(json_object* message, std::string& error, int& code) {
  code = kErrInternal;
  json_object* method_obj = nullptr;
  if (!json_object_is_type(message, json_type_object) ||
      !json_object_object_get_ex(message, "method", &method_obj) ||
      !json_object_is_type(method_obj, json_type_string)) {
    code = kErrInvalidRequest;
    error = "invalid JSON-RPC envelope";
    return nullptr;
  }
  const std::string method = json_object_get_string(method_obj);
  json_object* params = nullptr;
  if (!json_object_object_get_ex(message, "params", &params)) params = nullptr;

  if (method == "initialize") {
    std::string version = "2025-11-25";
    json_object* requested = nullptr;
    if (params != nullptr && json_object_object_get_ex(params, "protocolVersion", &requested) &&
        json_object_is_type(requested, json_type_string)) {
      version = json_object_get_string(requested);
    }
    if (version != "2025-11-25" && version != "2025-06-18" && version != "2025-03-26") {
      code = kErrInvalidParams;
      error = "unsupported MCP protocol version";
      return nullptr;
    }
    json_object* result = json_object_new_object();
    json_object_object_add(result, "protocolVersion", json_object_new_string(version.c_str()));
    json_object* capabilities = json_object_new_object();
    json_object* tools = json_object_new_object();
    json_object_object_add(tools, "listChanged", json_object_new_boolean(0));
    json_object_object_add(capabilities, "tools", tools);
    json_object_object_add(result, "capabilities", capabilities);
    json_object* server_info = json_object_new_object();
    json_object_object_add(server_info, "name", json_object_new_string("ipx-mcp-reference-cpp"));
    json_object_object_add(server_info, "version", json_object_new_string("1.0.0"));
    json_object_object_add(result, "serverInfo", server_info);
    code = 0;
    return result;
  }
  if (method == "ping") {
    code = 0;
    return json_object_new_object();
  }
  if (method == "tools/list") {
    json_object* tools = json_object_new_array();
    json_object* tool = json_object_new_object();
    json_object_object_add(tool, "name", json_object_new_string(kToolName.data()));
    json_object_object_add(tool, "description", json_object_new_string("查询企业 CRM 客户信息"));
    json_object_object_add(tool, "inputSchema", buildToolSchema());
    json_object_array_add(tools, tool);
    json_object* report_tool = json_object_new_object();
    json_object_object_add(report_tool, "name", json_object_new_string(kReportToolName.data()));
    json_object_object_add(report_tool, "description", json_object_new_string("根据客户等级生成经营分析报告"));
    json_object_object_add(report_tool, "inputSchema", reportToolSchema());
    json_object_array_add(tools, report_tool);
    json_object* result = json_object_new_object();
    json_object_object_add(result, "tools", tools);
    code = 0;
    return result;
  }
  if (method == "tools/call") {
    json_object* name_obj = nullptr;
    if (params == nullptr || !json_object_object_get_ex(params, "name", &name_obj)) {
      code = kErrToolNotFound;
      error = "unknown tool: ";
      return nullptr;
    }
    const std::string name = json_object_get_string(name_obj);
    if (name != kToolName && name != kReportToolName) {
      code = kErrToolNotFound;
      error = "unknown tool: " + name;
      return nullptr;
    }
    json_object* arguments = nullptr;
    if (!json_object_object_get_ex(params, "arguments", &arguments)) arguments = nullptr;
    if (name == kReportToolName) {
      json_object* report = buildReport(arguments, error);
      if (report == nullptr) {
        code = kErrInvalidParams;
        return nullptr;
      }
      json_object* report_result = json_object_new_object();
      json_object* report_content = json_object_new_array();
      json_object* report_entry = json_object_new_object();
      json_object_object_add(report_entry, "type", json_object_new_string("text"));
      json_object_object_add(report_entry, "text", json_object_new_string(json_object_get_string(json_object_object_get(report, "report"))));
      json_object_array_add(report_content, report_entry);
      json_object_object_add(report_result, "content", report_content);
      json_object_object_add(report_result, "structuredContent", report);
      json_object_object_add(report_result, "isError", json_object_new_boolean(0));
      code = 0;
      return report_result;
    }
    json_object* record = lookupCustomer(arguments, error);
    if (record == nullptr) {
      code = kErrInvalidParams;
      return nullptr;
    }
    char summary[256] = {0};
    std::snprintf(summary, sizeof(summary), "客户 %s 姓名 %s 等级 %s",
                  json_object_get_string(json_object_object_get(record, "customer_id")),
                  json_object_get_string(json_object_object_get(record, "name")),
                  json_object_get_string(json_object_object_get(record, "level")));
    json_object* result = json_object_new_object();
    json_object* content = json_object_new_array();
    json_object* entry = json_object_new_object();
    json_object_object_add(entry, "type", json_object_new_string("text"));
    json_object_object_add(entry, "text", json_object_new_string(summary));
    json_object_array_add(content, entry);
    json_object_object_add(result, "content", content);
    json_object_object_add(result, "structuredContent", record);
    json_object_object_add(result, "isError", json_object_new_boolean(0));
    code = 0;
    return result;
  }
  code = kErrMethodNotFound;
  error = "unknown method: " + method;
  return nullptr;
}

bool readRequest(int client, Request& request) {
  std::string buffer;
  std::size_t header_end = std::string::npos;
  char line[4096];
  while (true) {
    const ssize_t read_bytes = recv(client, line, sizeof(line), 0);
    if (read_bytes <= 0) return false;
    buffer.append(line, static_cast<std::size_t>(read_bytes));
    header_end = buffer.find("\r\n\r\n");
    if (header_end != std::string::npos) break;
    if (buffer.size() > 65536) return false;
  }
  std::string head = buffer.substr(0, header_end);
  request.body = buffer.substr(header_end + 4);

  std::size_t line_start = 0;
  bool first = true;
  while (line_start < head.size()) {
    std::size_t line_end = head.find("\r\n", line_start);
    if (line_end == std::string::npos) line_end = head.size();
    std::string line_text = head.substr(line_start, line_end - line_start);
    line_start = line_end + 2;
    if (first) {
      first = false;
      const auto space = line_text.find(' ');
      if (space != std::string::npos) {
        request.method = line_text.substr(0, space);
        std::size_t next = line_text.find(' ', space + 1);
        request.path = line_text.substr(space + 1, next == std::string::npos ? std::string::npos : next - space - 1);
      }
      continue;
    }
    const auto colon = line_text.find(':');
    if (colon != std::string::npos) {
      std::string name = trim(line_text.substr(0, colon));
      std::string value = trim(line_text.substr(colon + 1));
      for (char& c : name) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
      request.headers[name] = value;
    }
  }

  const auto length_it = request.headers.find("content-length");
  if (length_it != request.headers.end()) {
    const std::size_t expected = static_cast<std::size_t>(std::strtoul(length_it->second.c_str(), nullptr, 10));
    if (expected > kMaxBodyBytes) return false;
    while (request.body.size() < expected) {
      const ssize_t read_bytes = recv(client, line, sizeof(line), 0);
      if (read_bytes <= 0) break;
      request.body.append(line, static_cast<std::size_t>(read_bytes));
    }
    request.body.resize(expected);
  }
  return true;
}

}  // namespace

int main() {
  int port = 8207;
  if (const char* port_env = std::getenv("IPX_MCP_PORT"); port_env != nullptr && port_env[0] != '\0') {
    port = std::atoi(port_env);
  }
  ::signal(SIGPIPE, SIG_IGN);

  const int server_fd = socket(AF_INET, SOCK_STREAM, 0);
  if (server_fd < 0) {
    std::perror("socket");
    return 1;
  }
  int reuse = 1;
  setsockopt(server_fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));

  sockaddr_in address{};
  address.sin_family = AF_INET;
  address.sin_port = htons(static_cast<std::uint16_t>(port));
  inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
  if (bind(server_fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) < 0) {
    std::perror("bind");
    return 1;
  }
  if (listen(server_fd, 32) < 0) {
    std::perror("listen");
    return 1;
  }
  std::fprintf(stderr, "ipx-mcp-reference-cpp listening on 127.0.0.1:%d\n", port);

  for (;;) {
    const int client_fd = accept(server_fd, nullptr, nullptr);
    if (client_fd < 0) continue;

    Request request;
    if (!readRequest(client_fd, request)) {
      close(client_fd);
      continue;
    }
    const std::size_t query = request.path.find('?');
    const std::string route = query == std::string::npos ? request.path : request.path.substr(0, query);

    if (request.method == "GET" && route == "/health") {
      json_object* health = json_object_new_object();
      json_object_object_add(health, "status", json_object_new_string("ok"));
      json_object_object_add(health, "service", json_object_new_string("ipx-mcp-reference-cpp"));
      json_object_object_add(health, "protocol", json_object_new_string(kSignatureVersion.data()));
      json_object_object_add(health, "auth_mode", json_object_new_string(std::string(authMode()).c_str()));
      json_object_object_add(health, "timestamp", json_object_new_int(static_cast<int64_t>(std::time(nullptr))));
      sendJson(client_fd, 200, "OK", health);
      json_object_put(health);
      close(client_fd);
      continue;
    }
    if (request.method != "POST" || route != "/mcp") {
      sendJson(client_fd, 404, "Not Found", json_object_new_object());
      close(client_fd);
      continue;
    }
    const std::string_view mode = authMode();
    if (!checkAccept(request)) {
      sendRpcErrorStatus(client_fd, nullptr, kErrInvalidRequest,
                         "Accept must include application/json and text/event-stream", 406, "Not Acceptable");
      close(client_fd);
      continue;
    }
    if (!checkProtocolVersion(request)) {
      sendRpcError(client_fd, nullptr, kErrInvalidParams, "unsupported MCP protocol version");
      close(client_fd);
      continue;
    }
    if (mode == kAuthModeBearer) {
      if (!verifyBearer(request)) {
        sendRpcError(client_fd, nullptr, kErrUnauthorized, "invalid bearer token");
        close(client_fd);
        continue;
      }
    } else if (mode == kAuthModeHmac) {
      const char* secret = std::getenv("IPX_INTERNAL_HMAC_SECRET");
      if (secret == nullptr || secret[0] == '\0') {
        sendRpcError(client_fd, nullptr, kErrInternal, "IPX_INTERNAL_HMAC_SECRET is not configured");
        close(client_fd);
        continue;
      }
      if (!verifyIdentity(request)) {
        sendRpcError(client_fd, nullptr, kErrUnauthorized, "invalid internal signature");
        close(client_fd);
        continue;
      }
    } else {
      sendRpcError(client_fd, nullptr, kErrUnauthorized, "unsupported auth mode");
      close(client_fd);
      continue;
    }

    json_object* message = json_tokener_parse(request.body.c_str());
    if (message == nullptr) {
      sendRpcError(client_fd, nullptr, kErrParse, "request body is not valid JSON");
      close(client_fd);
      continue;
    }
    json_object* method_obj = nullptr;
    if (json_object_object_get_ex(message, "method", &method_obj) &&
        json_object_is_type(method_obj, json_type_string) &&
        std::strncmp(json_object_get_string(method_obj), "notifications/", 14) == 0) {
      const char* ack = "HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
      (void)!write(client_fd, ack, std::strlen(ack));
      json_object_put(message);
      close(client_fd);
      continue;
    }

    std::string error;
    int code = 0;
    json_object* result = handleRpc(message, error, code);
    if (result == nullptr) {
      json_object* id = nullptr;
      if (!json_object_object_get_ex(message, "id", &id)) id = nullptr;
      sendRpcError(client_fd, id, code, error);
    } else {
      json_object* root = json_object_new_object();
      json_object_object_add(root, "jsonrpc", json_object_new_string("2.0"));
      json_object* id = nullptr;
      if (json_object_object_get_ex(message, "id", &id)) {
        json_object_object_add(root, "id", json_object_get(id));
      } else {
        json_object_object_add(root, "id", json_object_new_null());
      }
      json_object_object_add(root, "result", result);
      sendJson(client_fd, 200, "OK", root);
      json_object_put(root);
    }
    json_object_put(message);
    close(client_fd);
  }
}
