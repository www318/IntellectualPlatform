#!/usr/bin/env python3
"""严格校验 deployments/k8s 的清单自洽性（`make k8s-validate` 调用）。

不依赖 kubectl / kubeconform / docker，只需要 Python 3 + PyYAML。检查项：

1. YAML 严格解析：重复 key、非字符串 key、多文档、必填元数据、命名空间（全部 ipx）、
   对象重名、未知 Kind、禁止在 apply 目录里放明文 Secret。
2. 镜像固定：每个容器镜像必须带 tag、不能是 latest、tag 含数字；容器角色与固定镜像的
   精确映射（postgres:17-alpine、flyway/flyway:10.20-alpine、qdrant:v1.20.3 等）；
   第一方镜像 tag 必须等于 pyproject 的版本；与 deployments/compose/compose.yaml 的
   对应服务同仓库且版本不落后（允许清单比 compose 更精确，如 redis 7.4 vs 7）。
3. 引用检查：
   - envFrom / env.valueFrom(secretKeyRef|configMapKeyRef) / volumes(configMap|secret|
     persistentVolumeClaim) / volumeMounts / subPath 全部存在；
   - Service selector 必须匹配至少一个 workload 的 Pod 标签，targetPort（名称或端口号）
     必须真实存在于匹配 Pod 的 containerPort；
   - 任何 ConfigMap 值或 env 值里出现的 `<svc>.ipx.svc.cluster.local[:port]` 必须有对应
     Service，带端口时该端口必须由 Service 暴露；
   - HPA 的 scaleTargetRef 指向存在的 Deployment。
4. 配置契约：ipx-config 必备键、结构性值（Qdrant URL/collection、identity URL、
   otel endpoint、MCP URL 以 /mcp 结尾、ClamAV host/port、redis URL 等）、禁止敏感键；
   IPX_DB_APP_PASSWORD 与 IPX_DATABASE_URL、RABBITMQ_PASSWORD 与 RABBITMQ_URL 等一致；
   examples/ipx-secrets.example.yaml 的键集合覆盖所有 secretKeyRef/envFrom，且占位值自洽；
   所有 Secret 引用只能是 ipx-secrets 或外部 TLS Secret ipx-edge-tls。
5. 安全与可靠性基线：每个容器 allowPrivilegeEscalation=false、显式 imagePullPolicy、
   requests/limits 齐全且 limit>=request、Pod 启用 RuntimeDefault seccomp；非 root 容器
   必须 drop ALL capabilities 且 runAsUser>0；root 只允许 qdrant/clamav/flyway（注释说明
   原因）；无状态应用（api/edge/identity/mcp-server/otel-collector）根文件系统只读；
   Deployment 均有 readiness+liveness 探针；PVC 有 accessModes + storage。
6. 任务契约：ipx-migrate Job（flyway 10、挂 ipx-migrations 到 /flyway/sql、用超级用户
   ipx + POSTGRES_PASSWORD、migrate）、ipx-backup CronJob（postgres:17-alpine、超级用户
   ipx、PGPASSWORD 来自 Secret、挂 ipx-backups、pg_dump -Fc --no-owner + pg_restore --list
   校验 + sha256 + 14 天保留）、postgres Deployment（17、ipx_app 初始化、init 脚本挂载）。
7. 防漂移：ipx-migrations ConfigMap 与 deployments/postgres/migrations/V*.sql 逐字节一致且
   <1MiB；ipx-postgres-init 与 deployments/postgres/init/01-create-app-role.sh 一致；
   ipx-otel-collector-config 与 deployments/observability/otel-collector.yaml 一致；
   identity 自带迁移与主迁移目录逐字节一致。

用法：
  python3 scripts/validate_k8s.py [--root REPO_ROOT] [--verbose]

退出码 0 = 全部通过；1 = 有错误（逐条打印 FAIL 行）。不访问网络、不改文件。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print("FAIL: PyYAML is required (pip install pyyaml)", file=sys.stderr)
    raise SystemExit(2)


# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
NAMESPACE = "ipx"
K8S_DIR = Path("deployments/k8s")
COMPOSE_FILE = Path("deployments/compose/compose.yaml")
MIGRATIONS_DIR = Path("deployments/postgres/migrations")
IDENTITY_MIGRATIONS_DIR = Path("services/identity-java/src/main/resources/db/migration")
POSTGRES_INIT_FILE = Path("deployments/postgres/init/01-create-app-role.sh")
OTEL_CONFIG_FILE = Path("deployments/observability/otel-collector.yaml")
SECRET_EXAMPLE_FILE = K8S_DIR / "examples" / "ipx-secrets.example.yaml"

ALLOWED_KINDS = {
    "Namespace", "ConfigMap", "Secret", "PersistentVolumeClaim", "Deployment",
    "Service", "Job", "CronJob", "HorizontalPodAutoscaler",
}
CLUSTER_SCOPED_KINDS = {"Namespace"}

REQUIRED_DEPLOYMENTS = {
    "api", "edge", "identity", "mcp-server", "postgres", "redis", "qdrant",
    "rabbitmq", "clamav", "otel-collector",
}
REQUIRED_SERVICES = set(REQUIRED_DEPLOYMENTS)
REQUIRED_PVCS = {
    "ipx-postgres-data", "ipx-redis-data", "ipx-qdrant-data", "ipx-rabbitmq-data",
    "ipx-clamav-db", "ipx-backups",
}
REQUIRED_CONFIGMAPS = {
    "ipx-config", "ipx-edge-config", "ipx-migrations", "ipx-postgres-init",
    "ipx-otel-collector-config",
}
REQUIRED_JOBS = {"ipx-migrate"}
REQUIRED_CRONJOBS = {"ipx-backup"}
REQUIRED_HPAS = {"api"}

K8S_DIR_NAMESPACE = NAMESPACE
DNS11123_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
DNS1123_SUBDOMAIN = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
IANA_PORT_NAME = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
DNS_REF = re.compile(r"(?<![a-z0-9.-])([a-z0-9](?:[a-z0-9-]*[a-z0-9])?)\.ipx\.svc\.cluster\.local(?::(\d+))?(?![a-z0-9.-])")
PLACEHOLDER = re.compile(r"REPLACE-with|REPLACE\b|change-this|replace-this|changeme|CHANGEME|CHANGE_ME")

# 允许以 root 运行的容器（(kind, workload name)）：镜像自身入口需要 root 做初始化。
ROOT_ALLOWED = {
    ("Deployment", "qdrant"),      # 官方镜像默认 uid 0；不做 chown/入口降权
    ("Deployment", "clamav"),      # /init 以 root chown /var/lib/clamav、改写配置后降权到 clamav
    ("Job", "ipx-migrate"),        # flyway/flyway 镜像默认 root，仅执行一次迁移
}
# 根文件系统必须只读的容器（无状态应用）；数据库/队列需要写各自的数据/运行目录。
READONLY_REQUIRED = {"api", "edge", "identity", "mcp-server", "otel-collector"}

# compose 服务 -> 清单容器（用于版本基线对比）
COMPOSE_PARITY = {
    "postgres": ("Deployment", "postgres", "postgres"),
    "db-migrate": ("Job", "ipx-migrate", "flyway"),
    "redis": ("Deployment", "redis", "redis"),
    "qdrant": ("Deployment", "qdrant", "qdrant"),
    "rabbitmq": ("Deployment", "rabbitmq", "rabbitmq"),
    "edge": ("Deployment", "edge", "nginx"),
    "otel-collector": ("Deployment", "otel-collector", "otel-collector"),
}

REQUIRED_CONFIG_KEYS = {
    "IPX_ENV", "IPX_STRICT_SECRETS", "IPX_RATE_LIMIT_PER_MINUTE", "IPX_INGESTION_MODE",
    "IPX_VECTOR_BACKEND", "IPX_QDRANT_URL", "IPX_QDRANT_COLLECTION", "IPX_EMBEDDING_PROVIDER",
    "IPX_EMBEDDING_DIM", "IPX_ANSWER_MODE", "IPX_PLANNER_MODE", "IPX_WORKSPACE_ROOT",
    "IPX_PLUGIN_DATA_DIR", "IPX_IDENTITY_URL", "IPX_OTEL_ENABLED", "IPX_OTEL_ENDPOINT",
    "IPX_VIRUS_SCAN_MODE", "IPX_CLAMAV_HOST", "IPX_CLAMAV_PORT", "IPX_MCP_SERVER_URL",
    "IPX_MCP_ALLOWED_HOSTS", "IPX_REDIS_URL",
}
# ipx-config 里必须精确等于的值（引用/拓扑一致性）。可调参数不在此表，只要求非空。
STRUCTURAL_CONFIG = {
    "IPX_ENV": "prod",
    "IPX_STRICT_SECRETS": "true",
    "IPX_VECTOR_BACKEND": "qdrant",
    "IPX_QDRANT_URL": "http://qdrant.ipx.svc.cluster.local:6333",
    "IPX_QDRANT_COLLECTION": "ipx_chunks",
    "IPX_EMBEDDING_PROVIDER": "hash",
    "IPX_EMBEDDING_DIM": "1024",
    "IPX_WORKSPACE_ROOT": "/var/lib/ipx/workspaces",
    "IPX_PLUGIN_DATA_DIR": "/app/data/plugins",
    "IPX_IDENTITY_URL": "http://identity.ipx.svc.cluster.local:8081",
    "IPX_OTEL_ENABLED": "true",
    "IPX_OTEL_ENDPOINT": "http://otel-collector.ipx.svc.cluster.local:4318/v1/traces",
    "IPX_VIRUS_SCAN_MODE": "required",
    "IPX_CLAMAV_HOST": "clamav.ipx.svc.cluster.local",
    "IPX_CLAMAV_PORT": "3310",
    "IPX_MCP_SERVER_URL": "http://mcp-server.ipx.svc.cluster.local:8104/mcp",
    "IPX_REDIS_URL": "redis://redis.ipx.svc.cluster.local:6379/0",
}
FORBIDDEN_CONFIG_KEY = re.compile(r"(PASSWORD|API_KEY|TOKEN|JWT|DATABASE_URL|RABBITMQ_URL|_SECRET$)")

REQUIRED_SECRET_KEYS = {
    "IPX_JWT_SECRET", "IPX_SECRET_KEY", "IPX_INTERNAL_HMAC_SECRET", "POSTGRES_PASSWORD",
    "IPX_DB_APP_PASSWORD", "IPX_DATABASE_URL", "RABBITMQ_PASSWORD", "RABBITMQ_URL",
    "IPX_CHAT_BASE_URL", "IPX_CHAT_API_KEY", "IPX_CHAT_MODEL",
}
EXTERNAL_SECRETS = {"ipx-edge-tls"}
EDGE_TLS_KEYS = {"tls.crt", "tls.key"}


# --------------------------------------------------------------------------- #
# 严格 YAML 加载
# --------------------------------------------------------------------------- #
class StrictLoader(yaml.SafeLoader):
    """SafeLoader + 重复 key / 非字符串 key 检测。"""


def _construct_mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise yaml.constructor.ConstructorError(
                None, None, f"mapping key must be a string, got {key!r}", key_node.start_mark
            )
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate mapping key {key!r}", key_node.start_mark
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def load_yaml_docs(path: Path):
    """返回 (docs, error_message_or_None)。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [], f"cannot read: {exc}"
    try:
        docs = list(yaml.load_all(text, Loader=StrictLoader))
    except yaml.YAMLError as exc:
        return [], f"invalid YAML: {exc}"
    return [d for d in docs if d is not None], None


# --------------------------------------------------------------------------- #
# 数值/名称辅助
# --------------------------------------------------------------------------- #
def parse_cpu(value):
    """返回 millicores；非法返回 None。"""
    if isinstance(value, bool):
        return None
    s = str(value).strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(m?)", s)
    if not m:
        return None
    number = float(m.group(1))
    return number if m.group(2) == "m" else number * 1000.0


MEMORY_UNITS = {
    "": 1, "Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4,
    "K": 1000, "M": 1000**2, "G": 1000**3, "T": 1000**4,
    "k": 1000,
}


def parse_memory(value):
    """返回字节数；非法返回 None。"""
    if isinstance(value, bool):
        return None
    s = str(value).strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(Ki|Mi|Gi|Ti|K|M|G|T|k|m)?", s)
    if not m:
        return None
    unit = m.group(2) or ""
    if unit == "m":
        return float(m.group(1)) / 1000.0
    return float(m.group(1)) * MEMORY_UNITS[unit]


def is_valid_port_name(name):
    return (
        isinstance(name, str)
        and len(name) <= 15
        and bool(IANA_PORT_NAME.fullmatch(name))
        and any(c.isalpha() for c in name)
        and "--" not in name
    )


def split_image(image):
    """返回 (repository, tag_or_None, digest_or_None)。"""
    ref = image.split("@", 1)[0]
    digest = image.split("@", 1)[1] if "@" in image else None
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        repo, tag = ref.rsplit(":", 1)
        return repo, tag, digest
    return ref, None, digest


def version_from_tag(tag):
    m = re.match(r"^v?(\d+(?:\.\d+)*)", tag or "")
    return m.group(1) if m else None


def version_is_compatible(manifest_tag, compose_tag):
    """清单版本可以等于 compose 版本，或比它更精确（compose=7 允许 7.4）。"""
    mv = version_from_tag(manifest_tag)
    cv = version_from_tag(compose_tag)
    if mv is None or cv is None:
        return False
    return mv == cv or mv.startswith(cv + ".")


# --------------------------------------------------------------------------- #
# 校验器
# --------------------------------------------------------------------------- #
class Validator:
    def __init__(self, root: Path):
        self.root = root
        self.errors: list[str] = []
        self.checks = 0
        self.stats = {
            "files": 0, "objects": 0, "deployments": 0, "services": 0, "pvcs": 0,
            "configmaps": 0, "jobs": 0, "cronjobs": 0, "hpas": 0, "containers": 0,
        }
        self.objects = []          # list[(file, doc)]
        self.by_kind: dict[str, dict[str, dict]] = {}
        self.workloads = []        # normalized workload dicts
        self.versions = {}

    # ---- 基础设施 -------------------------------------------------------- #
    def error(self, message):
        self.errors.append(message)

    def check(self, condition, message):
        self.checks += 1
        if not condition:
            self.errors.append(message)
        return bool(condition)

    def need_dict(self, value, ctx):
        if isinstance(value, dict):
            return value
        self.error(f"{ctx}: expected mapping, got {type(value).__name__}")
        return {}

    def need_list(self, value, ctx):
        if isinstance(value, list):
            return value
        self.error(f"{ctx}: expected list, got {type(value).__name__}")
        return []

    def rel(self, path: Path):
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def get(self, kind, name):
        return self.by_kind.get(kind, {}).get(name)

    def configmap(self, name):
        return self.get("ConfigMap", name)

    # ---- 1. 加载与结构 ---------------------------------------------------- #
    def load(self):
        k8s_dir = self.root / K8S_DIR
        if not k8s_dir.is_dir():
            self.error(f"{K8S_DIR}: directory missing")
            return
        files = sorted(k8s_dir.glob("*.yaml"))
        if not files:
            self.error(f"{K8S_DIR}: no *.yaml manifests found")
            return
        self.stats["files"] = len(files)
        for path in files:
            rel = self.rel(path)
            docs, parse_error = load_yaml_docs(path)
            if parse_error:
                self.error(f"{rel}: {parse_error}")
                continue
            if not docs:
                self.error(f"{rel}: file contains no YAML documents")
                continue
            for index, doc in enumerate(docs):
                ctx = f"{rel} doc[{index + 1}]"
                if not isinstance(doc, dict):
                    self.error(f"{ctx}: document must be a mapping")
                    continue
                kind = doc.get("kind")
                api = doc.get("apiVersion")
                meta = doc.get("metadata")
                if not isinstance(kind, str) or not kind:
                    self.error(f"{ctx}: missing kind")
                    continue
                if not isinstance(api, str) or not api:
                    self.error(f"{ctx} {kind}: missing apiVersion")
                if not isinstance(meta, dict):
                    self.error(f"{ctx} {kind}: missing metadata mapping")
                    continue
                name = meta.get("name")
                if not isinstance(name, str) or not name:
                    self.error(f"{ctx} {kind}: missing metadata.name")
                    continue
                self.stats["objects"] += 1
                object_ctx = f"{rel} {kind}/{name}"
                self.check(kind in ALLOWED_KINDS, f"{object_ctx}: unsupported kind {kind!r}")
                label_re = DNS11123_LABEL if kind in ("Namespace", "Service") else DNS1123_SUBDOMAIN
                self.check(
                    bool(label_re.fullmatch(name)) and len(name) <= (63 if kind in ("Namespace", "Service") else 253),
                    f"{object_ctx}: metadata.name is not a valid DNS name",
                )
                ns = meta.get("namespace")
                if kind == "Namespace":
                    self.check(ns is None, f"{object_ctx}: Namespace must not set metadata.namespace")
                    self.check(name == NAMESPACE, f"{object_ctx}: Namespace must be {NAMESPACE!r}")
                elif kind in ALLOWED_KINDS:
                    self.check(ns == K8S_DIR_NAMESPACE, f"{object_ctx}: metadata.namespace must be {K8S_DIR_NAMESPACE!r}, got {ns!r}")
                if kind == "Secret" and API_APPLY_DIR(path):
                    self.error(f"{object_ctx}: plaintext Secret must not live in the apply directory; use examples/ or an external secret manager")
                key = (kind, name)
                if key in self.by_kind.get("__seen__", {}):
                    self.error(f"{object_ctx}: duplicate {kind}/{name}")
                self.by_kind.setdefault("__seen__", {})[key] = object_ctx
                if kind in ALLOWED_KINDS:
                    self.by_kind.setdefault(kind, {})[name] = doc
                    self.objects.append((path, doc))
        self.build_workloads()

    def build_workloads(self):
        for path, doc in self.objects:
            kind = doc["kind"]
            name = doc["metadata"]["name"]
            if kind not in ("Deployment", "Job", "CronJob"):
                continue
            spec = doc.get("spec") or {}
            if kind == "Deployment":
                template = spec.get("template") or {}
                replicas = spec.get("replicas", 1)
                self.check(
                    isinstance(replicas, int) and not isinstance(replicas, bool) and replicas >= 1,
                    f"{self.rel(path)} Deployment/{name}: spec.replicas must be an integer >= 1",
                )
                self.stats["deployments"] += 1
            elif kind == "Job":
                template = spec.get("template") or {}
                self.stats["jobs"] += 1
            else:
                job_template = spec.get("jobTemplate") or {}
                template = (job_template.get("spec") or {}).get("template") or {}
                self.stats["cronjobs"] += 1
            template_meta = template.get("metadata") or {}
            pod = template.get("spec") or {}
            labels = template_meta.get("labels") or {}
            self.workloads.append({
                "kind": kind, "name": name, "doc": doc, "spec": spec, "pod": pod,
                "labels": labels if isinstance(labels, dict) else {},
                "path": path, "ctx": f"{self.rel(path)} {kind}/{name}",
            })
        for path, doc in self.objects:
            kind = doc["kind"]
            if kind == "Service":
                self.stats["services"] += 1
            elif kind == "PersistentVolumeClaim":
                self.stats["pvcs"] += 1
            elif kind == "ConfigMap":
                self.stats["configmaps"] += 1
            elif kind == "HorizontalPodAutoscaler":
                self.stats["hpas"] += 1

    # ---- 2. 必需对象 + 镜像 ----------------------------------------------- #
    def check_required_objects(self):
        expectations = [
            ("Deployment", REQUIRED_DEPLOYMENTS),
            ("Service", REQUIRED_SERVICES),
            ("PersistentVolumeClaim", REQUIRED_PVCS),
            ("ConfigMap", REQUIRED_CONFIGMAPS),
            ("Job", REQUIRED_JOBS),
            ("CronJob", REQUIRED_CRONJOBS),
            ("HorizontalPodAutoscaler", REQUIRED_HPAS),
        ]
        for kind, names in expectations:
            have = set(self.by_kind.get(kind, {}))
            for missing in sorted(names - have):
                self.error(f"required {kind}/{missing} is missing (minimal self-consistent set)")
        self.check("Namespace" in self.by_kind and NAMESPACE in self.by_kind["Namespace"], f"required Namespace/{NAMESPACE} is missing")

    def read_project_version(self):
        path = self.root / "pyproject.toml"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            self.error(f"cannot read pyproject.toml: {exc}")
            return "0.0.0"
        try:
            import tomllib

            version = tomllib.loads(text).get("project", {}).get("version")
        except Exception:
            match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
            version = match.group(1) if match else None
        if not isinstance(version, str) or not version:
            self.error("pyproject.toml: cannot determine project.version")
            return "0.0.0"
        return version

    def expected_images(self):
        v = self.versions["project"]
        return {
            ("Deployment", "api", "api"): f"ipx/api:{v}",
            ("Deployment", "edge", "nginx"): "nginx:1.27-alpine",
            ("Deployment", "identity", "identity"): f"ipx/identity-java:{v}",
            ("Deployment", "mcp-server", "mcp-server"): f"ipx/mcp-server:{v}",
            ("Deployment", "postgres", "postgres"): "postgres:17-alpine",
            ("Deployment", "redis", "redis"): "redis:7.4-alpine",
            ("Deployment", "qdrant", "qdrant"): "qdrant/qdrant:v1.20.3",
            ("Deployment", "rabbitmq", "rabbitmq"): "rabbitmq:4.1-management-alpine",
            ("Deployment", "clamav", "clamav"): "clamav/clamav:1.4.7",
            ("Deployment", "otel-collector", "otel-collector"): "otel/opentelemetry-collector-contrib:0.111.0",
            ("Job", "ipx-migrate", "flyway"): "flyway/flyway:10.20-alpine",
            ("CronJob", "ipx-backup", "pgdump"): "postgres:17-alpine",
        }

    def check_image_ref(self, ctx, image, expected=None):
        if not isinstance(image, str) or not image:
            self.error(f"{ctx}: image must be a non-empty string")
            return
        repo, tag, digest = split_image(image)
        if expected is not None and image != expected:
            self.error(f"{ctx}: image must be pinned to {expected!r}, got {image!r}")
        if digest is None:
            if tag is None:
                self.error(f"{ctx}: image {image!r} has no tag (implicit latest is forbidden)")
            else:
                self.check(tag != "latest", f"{ctx}: image {image!r} uses latest")
                self.check(
                    bool(re.search(r"\d", tag)),
                    f"{ctx}: image tag {tag!r} is not a fixed version (must contain a digit)",
                )
        self.check(bool(repo) and "@" not in repo, f"{ctx}: malformed image reference {image!r}")

    def all_containers(self):
        """yield (workload, container, role, ctx)."""
        for wl in self.workloads:
            pod = wl["pod"]
            for role, field in (("main", "containers"), ("init", "initContainers"), ("ephemeral", "ephemeralContainers")):
                containers = pod.get(field) or []
                if not isinstance(containers, list):
                    self.error(f"{wl['ctx']}: spec.template.spec.{field} must be a list")
                    continue
                for idx, container in enumerate(containers):
                    if not isinstance(container, dict):
                        self.error(f"{wl['ctx']}: {field}[{idx}] must be a mapping")
                        continue
                    yield wl, container, role

    def check_images(self):
        expected_map = self.expected_images()
        for wl, container, role in self.all_containers():
            name = container.get("name")
            ctx = f"{wl['ctx']} container[{name}]"
            key = (wl["kind"], wl["name"], name)
            if role == "main":
                if key in expected_map:
                    self.check_image_ref(ctx, container.get("image"), expected=expected_map[key])
                else:
                    self.error(f"{ctx}: unexpected container (no image pin policy in validator; add one deliberately)")
                    self.check_image_ref(ctx, container.get("image"))
            else:
                self.error(f"{ctx}: {role} containers are not part of the minimal set; add an explicit policy")
                self.check_image_ref(ctx, container.get("image"))
            self.stats["containers"] += 1

    # ---- 3. configmap / 防漂移 / 密钥模板 --------------------------------- #
    def read_text(self, relpath):
        path = self.root / relpath
        try:
            return path.read_bytes().decode("utf-8")
        except OSError as exc:
            self.error(f"cannot read {relpath}: {exc}")
            return None
        except UnicodeDecodeError as exc:
            self.error(f"{relpath}: not UTF-8: {exc}")
            return None

    def check_pinned_sync_files(self):
        cm = self.configmap("ipx-postgres-init")
        if cm is not None:
            data = self.need_dict(cm.get("data"), "ConfigMap/ipx-postgres-init data")
            script = self.read_text(POSTGRES_INIT_FILE)
            if script is not None:
                actual = data.get("01-create-app-role.sh")
                self.check(
                    actual == script,
                    "ConfigMap/ipx-postgres-init key 01-create-app-role.sh is out of sync with "
                    f"{POSTGRES_INIT_FILE}; inline it again",
                )
        cm = self.configmap("ipx-otel-collector-config")
        if cm is not None:
            data = self.need_dict(cm.get("data"), "ConfigMap/ipx-otel-collector-config data")
            source = self.read_text(OTEL_CONFIG_FILE)
            if source is not None:
                actual = data.get("config.yaml")
                self.check(
                    actual == source,
                    "ConfigMap/ipx-otel-collector-config key config.yaml is out of sync with "
                    f"{OTEL_CONFIG_FILE}; inline it again",
                )

    def check_migrations_sync(self):
        migrations_dir = self.root / MIGRATIONS_DIR
        if not migrations_dir.is_dir():
            self.error(f"{MIGRATIONS_DIR}: directory missing")
            return
        files = sorted(migrations_dir.glob("V*.sql"), key=lambda p: p.name)
        self.check(bool(files), f"{MIGRATIONS_DIR}: no V*.sql migrations found")
        expected = {}
        for path in files:
            try:
                expected[path.name] = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                self.error(f"cannot read migration {path.name}: {exc}")
        cm = self.configmap("ipx-migrations")
        if cm is not None:
            data = self.need_dict(cm.get("data"), "ConfigMap/ipx-migrations data")
            actual_names = set(data)
            expected_names = set(expected)
            for missing in sorted(expected_names - actual_names)[:10]:
                self.error(f"ConfigMap/ipx-migrations missing key {missing!r} (run python3 scripts/sync_k8s_migrations.py)")
            for extra in sorted(actual_names - expected_names)[:10]:
                self.error(f"ConfigMap/ipx-migrations has stale key {extra!r} (run python3 scripts/sync_k8s_migrations.py)")
            drifted = sorted(n for n in expected_names & actual_names if data.get(n) != expected[n])
            for name in drifted[:10]:
                self.error(f"ConfigMap/ipx-migrations key {name!r} content differs from {MIGRATIONS_DIR / name} (run python3 scripts/sync_k8s_migrations.py)")
            self.check(
                all(isinstance(data.get(n), str) for n in expected_names & actual_names),
                "ConfigMap/ipx-migrations: all values must be strings",
            )
            if len(data) == len(expected) and not drifted:
                self.checks += 1  # 汇总为一条通过断言，避免刷 checks 计数
            total_bytes = 0
            for k, v in data.items():
                if isinstance(k, str) and isinstance(v, str):
                    total_bytes += len(k.encode("utf-8")) + len(v.encode("utf-8"))
            self.check(
                total_bytes < 1024 * 1024,
                f"ConfigMap/ipx-migrations data is {total_bytes} bytes, exceeds the 1MiB ConfigMap limit",
            )
            self.stats["migrations"] = len(expected)

        # identity 自带迁移副本必须与主迁移目录逐字节一致（否则 Flyway 兜底会与 Job 分叉）。
        identity_dir = self.root / IDENTITY_MIGRATIONS_DIR
        if not identity_dir.is_dir():
            self.error(f"{IDENTITY_MIGRATIONS_DIR}: directory missing")
            return
        identity_files = {p.name: p for p in identity_dir.glob("V*.sql")}
        only_identity = sorted(set(identity_files) - set(expected))
        only_main = sorted(set(expected) - set(identity_files))
        for name in only_main[:5]:
            self.error(f"identity migration copy is missing {name} (copy from {MIGRATIONS_DIR})")
        for name in only_identity[:5]:
            self.error(f"identity migration copy has extra file {name} not in {MIGRATIONS_DIR}")
        mismatched = []
        for name in sorted(set(expected) & set(identity_files)):
            try:
                if identity_files[name].read_bytes() != (migrations_dir / name).read_bytes():
                    mismatched.append(name)
            except OSError as exc:
                self.error(f"cannot read identity migration {name}: {exc}")
        for name in mismatched[:5]:
            self.error(f"identity migration {name} differs from {MIGRATIONS_DIR / name}; keep the copies byte-identical")
        self.check(
            not only_identity and not only_main and not mismatched,
            "identity classpath migrations must be byte-identical to deployments/postgres/migrations",
        )

    def load_secret_template(self):
        path = self.root / SECRET_EXAMPLE_FILE
        docs, err = load_yaml_docs(path)
        if err:
            self.error(f"{self.rel(path)}: {err}")
            self.secret_keys = set()
            return
        if len(docs) != 1:
            self.error(f"{self.rel(path)}: expected exactly one Secret document, got {len(docs)}")
            self.secret_keys = set()
            return
        doc = docs[0]
        ctx = f"{self.rel(path)} Secret"
        if doc.get("kind") != "Secret":
            self.error(f"{ctx}: kind must be Secret, got {doc.get('kind')!r}")
        meta = doc.get("metadata") or {}
        self.check(meta.get("name") == "ipx-secrets", f"{ctx}: metadata.name must be ipx-secrets")
        self.check(meta.get("namespace") == NAMESPACE, f"{ctx}: metadata.namespace must be {NAMESPACE!r}")
        self.check(doc.get("type") == "Opaque", f"{ctx}: type must be Opaque")
        string_data = doc.get("stringData")
        if not isinstance(string_data, dict):
            self.error(f"{ctx}: missing stringData mapping")
            self.secret_keys = set()
            return
        self.secret_keys = set(string_data)
        for missing in sorted(REQUIRED_SECRET_KEYS - self.secret_keys):
            self.error(f"{ctx}: stringData missing required key {missing!r} (referenced by Secret refs / docs)")
        for key, value in string_data.items():
            self.check(isinstance(value, str) and bool(value), f"{ctx}: stringData.{key} must be a non-empty string")
        # 模板必须是占位符，不能像真实密钥；也不能漏掉占位符直接留空。
        for key in sorted(REQUIRED_SECRET_KEYS & self.secret_keys):
            value = string_data.get(key)
            if not isinstance(value, str):
                continue
            if key == "IPX_CHAT_BASE_URL":
                self.check(value.startswith("https://"), f"{ctx}: IPX_CHAT_BASE_URL must be an https URL")
                continue
            if key == "IPX_CHAT_MODEL":
                self.check(bool(value.strip()), f"{ctx}: IPX_CHAT_MODEL must be non-empty")
                continue
            self.check(
                "REPLACE" in value,
                f"{ctx}: {key} must use a REPLACE... placeholder in the template (never a real secret)",
            )
        # 模板自洽：URL 中内嵌的账号/密码/主机必须与单独的键、Service 对应。
        db_url = string_data.get("IPX_DATABASE_URL", "")
        if isinstance(db_url, str):
            m = re.fullmatch(r"postgresql://([^:/@]+):([^@]*)@([^:/]+):(\d+)/([A-Za-z0-9_-]+)", db_url)
            if not m:
                self.error(f"{ctx}: IPX_DATABASE_URL must look like postgresql://user:pass@host:port/db, got {db_url!r}")
            else:
                user, password, host, port, dbname = m.groups()
                self.check(user == "ipx_app", f"{ctx}: IPX_DATABASE_URL user must be ipx_app (non-superuser, RLS), got {user!r}")
                self.check(password == string_data.get("IPX_DB_APP_PASSWORD"), f"{ctx}: IPX_DATABASE_URL password must equal IPX_DB_APP_PASSWORD")
                self.check(host == "postgres.ipx.svc.cluster.local", f"{ctx}: IPX_DATABASE_URL host must be postgres.ipx.svc.cluster.local, got {host!r}")
                self.check(port == "5432", f"{ctx}: IPX_DATABASE_URL port must be 5432")
                self.check(dbname == "ipx", f"{ctx}: IPX_DATABASE_URL database must be ipx")
        amqp_url = string_data.get("RABBITMQ_URL", "")
        if isinstance(amqp_url, str):
            m = re.fullmatch(r"amqp://([^:/@]+):([^@]*)@([^:/]+):(\d+)/(.*)", amqp_url)
            if not m:
                self.error(f"{ctx}: RABBITMQ_URL must look like amqp://user:pass@host:port/vhost, got {amqp_url!r}")
            else:
                user, password, host, port, vhost = m.groups()
                self.check(user == "ipx", f"{ctx}: RABBITMQ_URL user must be ipx, got {user!r}")
                self.check(password == string_data.get("RABBITMQ_PASSWORD"), f"{ctx}: RABBITMQ_URL password must equal RABBITMQ_PASSWORD")
                self.check(host == "rabbitmq.ipx.svc.cluster.local", f"{ctx}: RABBITMQ_URL host must be rabbitmq.ipx.svc.cluster.local, got {host!r}")
                self.check(port == "5672", f"{ctx}: RABBITMQ_URL port must be 5672")
                self.check(vhost in ("", "/", "%2F"), f"{ctx}: RABBITMQ_URL vhost should be the default '/'")
        # 非敏感项应放在 ConfigMap 而非 Secret。
        self.check(
            "IPX_CHAT_BASE_URL" not in (self.configmap("ipx-config") or {}).get("data", {}),
            f"{ctx}: IPX_CHAT_BASE_URL belongs in the Secret (contains API key config), not ipx-config",
        )

    def check_configmaps(self):
        for name, doc in self.by_kind.get("ConfigMap", {}).items():
            ctx = f"ConfigMap/{name}"
            data = self.need_dict(doc.get("data"), f"{ctx} data")
            for key, value in data.items():
                self.check(isinstance(value, str), f"{ctx}: data.{key} must be a string")
            if name in ("ipx-migrations", "ipx-postgres-init", "ipx-otel-collector-config"):
                # 这些 ConfigMap 的内容是从仓库源文件逐字节内联的（见 check_migrations_sync /
                # check_pinned_sync_files），源文件里的注释/默认值不是“清单里的开发默认值”，
                # 不做占位符扫描；它们由防漂移检查单独约束。
                continue
            for key, value in data.items():
                if isinstance(value, str):
                    found = PLACEHOLDER.search(value)
                    self.check(
                        found is None,
                        f"{ctx}: data.{key} contains placeholder/dev-default text {found.group(0) if found else ''!r}",
                    )
        cm = self.configmap("ipx-config")
        if cm is not None:
            data = self.need_dict(cm.get("data"), "ConfigMap/ipx-config data")
            for key in sorted(REQUIRED_CONFIG_KEYS - set(data)):
                self.error(f"ConfigMap/ipx-config missing required key {key!r}")
            for key, expected in STRUCTURAL_CONFIG.items():
                actual = data.get(key)
                if actual != expected:
                    self.error(f"ConfigMap/ipx-config {key} must be {expected!r}, got {actual!r}")
            for key in sorted(data):
                if FORBIDDEN_CONFIG_KEY.search(key):
                    self.error(f"ConfigMap/ipx-config must not contain sensitive key {key!r} (put it in Secret ipx-secrets)")
            allowed_hosts = data.get("IPX_MCP_ALLOWED_HOSTS")
            if isinstance(allowed_hosts, str):
                entries = {item.strip() for item in allowed_hosts.split(",") if item.strip()}
                for needed in ("mcp-server.ipx.svc.cluster.local:8104", "mcp-server:8104"):
                    self.check(needed in entries, f"ConfigMap/ipx-config IPX_MCP_ALLOWED_HOSTS must include {needed!r}")
            dim = data.get("IPX_EMBEDDING_DIM")
            if isinstance(dim, str):
                self.check(dim.isdigit() and int(dim) > 0, f"ConfigMap/ipx-config IPX_EMBEDDING_DIM must be a positive integer, got {dim!r}")
            collection = data.get("IPX_QDRANT_COLLECTION")
            if isinstance(collection, str):
                self.check(bool(collection.strip()), "ConfigMap/ipx-config IPX_QDRANT_COLLECTION must be non-empty")
                self.check(
                    re.search(r"_\d+$", collection) is None,
                    f"ConfigMap/ipx-config IPX_QDRANT_COLLECTION {collection!r} already ends with a dimension; API appends _<dim> (use ipx_chunks)",
                )
            mcp_url = data.get("IPX_MCP_SERVER_URL")
            if isinstance(mcp_url, str):
                self.check(mcp_url.endswith("/mcp"), f"ConfigMap/ipx-config IPX_MCP_SERVER_URL must end with /mcp, got {mcp_url!r}")
            for tunable in ("IPX_RATE_LIMIT_PER_MINUTE", "IPX_INGESTION_MODE", "IPX_ANSWER_MODE", "IPX_PLANNER_MODE"):
                value = data.get(tunable)
                self.check(isinstance(value, str) and bool(value.strip()), f"ConfigMap/ipx-config {tunable} must be a non-empty string")
        edge_cm = self.configmap("ipx-edge-config")
        if edge_cm is not None:
            data = self.need_dict(edge_cm.get("data"), "ConfigMap/ipx-edge-config data")
            nginx = data.get("nginx.conf")
            if not isinstance(nginx, str):
                self.error("ConfigMap/ipx-edge-config missing nginx.conf")
            else:
                for needle in (
                    "server api.ipx.svc.cluster.local:8000",
                    "proxy_pass http://ipx_api;",
                    "listen 8443 ssl;",
                    "ssl_certificate /etc/nginx/tls/tls.crt;",
                    "ssl_certificate_key /etc/nginx/tls/tls.key;",
                    "pid /tmp/nginx.pid;",
                ):
                    self.check(needle in nginx, f"ConfigMap/ipx-edge-config nginx.conf missing expected directive {needle!r}")
                self.check("return 308 https://" in nginx, "ConfigMap/ipx-edge-config nginx.conf must redirect HTTP to HTTPS")

    # ---- 4. Deployment / Pod 细节 ----------------------------------------- #
    def check_workloads(self):
        for wl in self.workloads:
            self.check_workload(wl)

    def check_workload(self, wl):
        kind, name, ctx, spec, pod = wl["kind"], wl["name"], wl["ctx"], wl["spec"], wl["pod"]
        labels = wl["labels"]
        self.check(isinstance(pod, dict) and bool(pod), f"{ctx}: missing pod template spec")
        self.check(isinstance(labels, dict) and bool(labels), f"{ctx}: pod template has no labels")
        if kind == "Deployment":
            selector = (spec.get("selector") or {}).get("matchLabels") if isinstance(spec.get("selector"), dict) else None
            if not isinstance(selector, dict) or not selector:
                self.error(f"{ctx}: spec.selector.matchLabels must be a non-empty mapping")
            else:
                self.check(all(labels.get(k) == v for k, v in selector.items()), f"{ctx}: spec.selector.matchLabels does not match pod template labels {labels!r}")
            self.check(spec.get("strategy", {}).get("type", "RollingUpdate") in ("RollingUpdate", "Recreate"), f"{ctx}: unknown deployment strategy")
        if kind == "Job":
            self.check(spec.get("backoffLimit", 6) >= 0, f"{ctx}: spec.backoffLimit must be >= 0")
            ttl = spec.get("ttlSecondsAfterFinished")
            self.check(isinstance(ttl, int) and ttl > 0, f"{ctx}: spec.ttlSecondsAfterFinished should be a positive integer so finished Jobs are cleaned up")
        if kind == "CronJob":
            self.check_workload_cronjob(wl)

        pod_sc = pod.get("securityContext") or {}
        self.check(isinstance(pod_sc, dict), f"{ctx}: pod securityContext must be a mapping")
        self.check_pod_seccomp(ctx, pod_sc, None)

        containers = pod.get("containers")
        if not isinstance(containers, list) or not containers:
            self.error(f"{ctx}: spec.template.spec.containers must be a non-empty list")
            return
        seen_container_names = set()
        for role, field in (("main", "containers"), ("init", "initContainers"), ("ephemeral", "ephemeralContainers")):
            group = pod.get(field) or []
            if not isinstance(group, list):
                continue
            for container in group:
                if not isinstance(container, dict):
                    continue
                cname = container.get("name")
                cctx = f"{ctx} container[{cname}]"
                if not isinstance(cname, str) or not DNS11123_LABEL.fullmatch(cname) or len(cname) > 63:
                    self.error(f"{cctx}: invalid container name")
                elif cname in seen_container_names:
                    self.error(f"{cctx}: duplicate container name")
                else:
                    seen_container_names.add(cname)
                self.check_container(wl, container, role, pod_sc)

        # 必需容器覆盖
        if kind in ("Deployment", "Job", "CronJob"):
            expected_names = {
                k[2] for k in self.expected_images() if k[0] == kind and k[1] == name
            }
            actual_names = {c.get("name") for c in containers if isinstance(c, dict)}
            for missing in sorted(expected_names - actual_names):
                self.error(f"{ctx}: expected container {missing!r} is missing")

    def check_pod_seccomp(self, ctx, pod_sc, container_sc):
        candidates = []
        if isinstance(container_sc, dict):
            candidates.append(container_sc.get("seccompProfile"))
        if isinstance(pod_sc, dict):
            candidates.append(pod_sc.get("seccompProfile"))
        for profile in candidates:
            if isinstance(profile, dict) and profile.get("type") in ("RuntimeDefault", "Localhost"):
                return True
        self.error(f"{ctx}: seccompProfile RuntimeDefault/Localhost is required (pod or container level)")
        return False

    def check_container(self, wl, container, role, pod_sc):
        kind, name, wctx = wl["kind"], wl["name"], wl["ctx"]
        cname = container.get("name")
        ctx = f"{wctx} container[{cname}]"
        csc = container.get("securityContext") or {}
        if not isinstance(csc, dict):
            self.error(f"{ctx}: container securityContext must be a mapping")
            csc = {}

        # imagePullPolicy：固定 tag 的镜像应显式 IfNotPresent/Never（避免隐式 Always 或漂移）。
        pull = container.get("imagePullPolicy")
        self.check(pull in ("IfNotPresent", "Never"), f"{ctx}: imagePullPolicy must be explicitly IfNotPresent or Never (got {pull!r})")

        # 端口
        ports = container.get("ports") or []
        port_items = []
        port_numbers, port_names = set(), set()
        if not isinstance(ports, list):
            self.error(f"{ctx}: ports must be a list")
            ports = []
        for p in ports:
            if not isinstance(p, dict):
                self.error(f"{ctx}: port entry must be a mapping")
                continue
            number = p.get("containerPort")
            if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 65535):
                self.error(f"{ctx}: invalid containerPort {number!r}")
                continue
            if number in port_numbers:
                self.error(f"{ctx}: duplicate containerPort {number}")
            port_numbers.add(number)
            pname = p.get("name")
            if pname is not None:
                if not is_valid_port_name(pname):
                    self.error(f"{ctx}: invalid port name {pname!r} (<=15 chars, lowercase alnum/-, at least one letter)")
                elif pname in port_names:
                    self.error(f"{ctx}: duplicate port name {pname!r}")
                port_names.add(pname)
            proto = p.get("protocol", "TCP")
            self.check(proto in ("TCP", "UDP", "SCTP"), f"{ctx}: unsupported protocol {proto!r}")
            port_items.append(p)

        # 探针（Deployment 必须有 readiness + liveness；Job/CronJob 不需要）
        for probe_name in ("readinessProbe", "livenessProbe"):
            probe = container.get(probe_name)
            if kind == "Deployment":
                self.check(isinstance(probe, dict), f"{ctx}: {probe_name} is required for Deployments")
            if probe is not None:
                self.validate_probe(ctx, probe_name, probe, port_numbers, port_names)
        if container.get("startupProbe") is not None:
            self.validate_probe(ctx, "startupProbe", container.get("startupProbe"), port_numbers, port_names)

        # 资源 requests/limits
        resources = container.get("resources")
        if not isinstance(resources, dict):
            self.error(f"{ctx}: resources mapping with requests/limits is required")
        else:
            for section in ("requests", "limits"):
                block = resources.get(section)
                if not isinstance(block, dict):
                    self.error(f"{ctx}: resources.{section} is required")
                    continue
                for res_name, parser in (("cpu", parse_cpu), ("memory", parse_memory)):
                    raw = block.get(res_name)
                    parsed = parser(raw) if raw is not None else None
                    self.check(parsed is not None and parsed > 0, f"{ctx}: resources.{section}.{res_name} must be a positive quantity, got {raw!r}")
            req = resources.get("requests") if isinstance(resources.get("requests"), dict) else {}
            lim = resources.get("limits") if isinstance(resources.get("limits"), dict) else {}
            for res_name, parser in (("cpu", parse_cpu), ("memory", parse_memory)):
                r, l = parser(req.get(res_name, "")), parser(lim.get(res_name, ""))
                if r is not None and l is not None:
                    self.check(l >= r, f"{ctx}: resources.limits.{res_name} ({lim.get(res_name)}) must be >= requests.{res_name} ({req.get(res_name)})")

        # 安全基线
        self.check(csc.get("allowPrivilegeEscalation") is False, f"{ctx}: securityContext.allowPrivilegeEscalation must be false")
        self.check_pod_seccomp(ctx, pod_sc, csc)

        def effective(key, default=None):
            return csc.get(key, pod_sc.get(key, default))

        run_as_non_root = effective("runAsNonRoot")
        run_as_user = effective("runAsUser")
        root_allowed = (kind, name) in ROOT_ALLOWED
        if run_as_non_root is True:
            self.check(
                isinstance(run_as_user, int) and not isinstance(run_as_user, bool) and run_as_user > 0,
                f"{ctx}: runAsNonRoot=true requires a numeric runAsUser > 0 (got {run_as_user!r})",
            )
            caps = csc.get("capabilities") or {}
            drop = [str(c).upper() for c in (caps.get("drop") or [])] if isinstance(caps, dict) else []
            self.check("ALL" in drop, f"{ctx}: non-root containers must drop ALL capabilities (got {caps!r})")
        else:
            self.check(
                root_allowed,
                f"{ctx}: runs as root without runAsNonRoot; only explicitly justified images may run as root "
                f"(allowed: {sorted(f'{k}/{n}' for k, n in ROOT_ALLOWED)})",
            )
            self.check(
                run_as_user in (None, 0),
                f"{ctx}: runs as root but sets runAsUser={run_as_user!r}; root images should leave uid unset or 0",
            )
        if name in READONLY_REQUIRED and kind == "Deployment":
            self.check(csc.get("readOnlyRootFilesystem") is True, f"{ctx}: readOnlyRootFilesystem must be true for stateless app {name}")

        # env / envFrom
        self.validate_env(wl, container, ctx)
        # volumes/mounts 在文件尾部统一检查（需要先收集全部容器卷）
        self.validate_container_mounts(wl, container, ctx)

    def validate_probe(self, ctx, probe_name, probe, port_numbers, port_names):
        pctx = f"{ctx} {probe_name}"
        if not isinstance(probe, dict):
            self.error(f"{pctx}: must be a mapping")
            return
        kinds = [k for k in ("httpGet", "tcpSocket", "exec", "grpc") if k in probe]
        if len(kinds) != 1:
            self.error(f"{pctx}: must define exactly one of httpGet/tcpSocket/exec/grpc")
            return
        kind = kinds[0]
        spec = probe[kind]
        if kind == "exec":
            command = spec.get("command") if isinstance(spec, dict) else None
            self.check(isinstance(command, list) and bool(command) and all(isinstance(c, str) and c for c in command), f"{pctx}: exec.command must be a non-empty list of strings")
        elif kind in ("httpGet", "tcpSocket", "grpc"):
            if not isinstance(spec, dict):
                self.error(f"{pctx}: {kind} must be a mapping")
                return
            port = spec.get("port")
            if isinstance(port, str):
                self.check(port in port_names, f"{pctx}: port name {port!r} is not a declared containerPort name ({sorted(port_names)})")
            elif isinstance(port, int) and not isinstance(port, bool):
                self.check(port in port_numbers, f"{pctx}: port {port} is not a declared containerPort ({sorted(port_numbers)})")
            else:
                self.error(f"{pctx}: port must be a name or number, got {port!r}")
            if kind == "httpGet":
                path = spec.get("path", "/")
                self.check(isinstance(path, str) and path.startswith("/"), f"{pctx}: httpGet.path must start with /")
        for field in ("initialDelaySeconds", "periodSeconds", "timeoutSeconds", "failureThreshold", "successThreshold"):
            value = probe.get(field)
            if value is not None:
                self.check(isinstance(value, int) and not isinstance(value, bool) and value >= 0, f"{pctx}: {field} must be a non-negative integer")
        for field in ("periodSeconds", "timeoutSeconds", "failureThreshold"):
            if field in probe:
                self.check(isinstance(probe[field], int) and probe[field] >= 1, f"{pctx}: {field} must be >= 1")

    def validate_env(self, wl, container, ctx):
        env_from = container.get("envFrom") or []
        if not isinstance(env_from, list):
            self.error(f"{ctx}: envFrom must be a list")
            env_from = []
        for item in env_from:
            if not isinstance(item, dict):
                self.error(f"{ctx}: envFrom entry must be a mapping")
                continue
            refs = [k for k in ("configMapRef", "secretRef") if k in item]
            if len(refs) != 1:
                self.error(f"{ctx}: envFrom entry must have exactly one of configMapRef/secretRef")
                continue
            ref = item[refs[0]]
            if not isinstance(ref, dict):
                self.error(f"{ctx}: envFrom.{refs[0]} must be a mapping")
                continue
            target = ref.get("name")
            if refs[0] == "configMapRef":
                self.check(target in self.by_kind.get("ConfigMap", {}), f"{ctx}: envFrom references missing ConfigMap {target!r}")
            else:
                self.check(target in self.secret_keys | EXTERNAL_SECRETS | {"ipx-secrets"}, f"{ctx}: envFrom references unknown Secret {target!r}")
            if "optional" in ref:
                self.check(isinstance(ref["optional"], bool), f"{ctx}: envFrom.{refs[0]}.optional must be boolean")
        env = container.get("env") or []
        if not isinstance(env, list):
            self.error(f"{ctx}: env must be a list")
            env = []
        seen = set()
        for item in env:
            if not isinstance(item, dict):
                self.error(f"{ctx}: env entry must be a mapping")
                continue
            ename = item.get("name")
            if not isinstance(ename, str) or not ename:
                self.error(f"{ctx}: env entry missing name")
                continue
            if ename in seen:
                self.error(f"{ctx}: duplicate env name {ename!r}")
            seen.add(ename)
            has_value = "value" in item
            has_from = "valueFrom" in item
            if has_value == has_from:
                self.error(f"{ctx}: env {ename} must set exactly one of value/valueFrom")
                continue
            if has_value:
                value = item.get("value")
                if not isinstance(value, str):
                    self.error(f"{ctx}: env {ename} value must be a string (quote it in YAML), got {value!r}")
                else:
                    found = PLACEHOLDER.search(value)
                    self.check(found is None, f"{ctx}: env {ename} contains placeholder/dev-default text {found.group(0) if found else ''!r}")
                continue
            vf = item.get("valueFrom")
            if not isinstance(vf, dict) or not vf:
                self.error(f"{ctx}: env {ename} valueFrom must be a non-empty mapping")
                continue
            sources = [k for k in ("configMapKeyRef", "secretKeyRef", "fieldRef", "resourceFieldRef") if k in vf]
            if len(sources) != 1:
                self.error(f"{ctx}: env {ename} valueFrom must define exactly one source, got {sources}")
                continue
            source = sources[0]
            ref = vf[source]
            if not isinstance(ref, dict):
                self.error(f"{ctx}: env {ename} valueFrom.{source} must be a mapping")
                continue
            if source == "configMapKeyRef":
                target = ref.get("name")
                key = ref.get("key")
                cm = self.configmap(target) if isinstance(target, str) else None
                if cm is None:
                    self.error(f"{ctx}: env {ename} references missing ConfigMap {target!r}")
                else:
                    data = cm.get("data") if isinstance(cm.get("data"), dict) else {}
                    self.check(key in data, f"{ctx}: env {ename} references missing key {key!r} in ConfigMap/{target}")
            elif source == "secretKeyRef":
                target = ref.get("name")
                key = ref.get("key")
                self.check(target == "ipx-secrets", f"{ctx}: env {ename} secretKeyRef must use Secret ipx-secrets, got {target!r}")
                self.check(key in self.secret_keys, f"{ctx}: env {ename} secretKeyRef key {key!r} is not in the Secret template ({SECRET_EXAMPLE_FILE})")
            elif source == "fieldRef":
                self.check(isinstance(ref.get("fieldPath"), str) and bool(ref.get("fieldPath")), f"{ctx}: env {ename} fieldRef.fieldPath is required")
            elif source == "resourceFieldRef":
                self.check(isinstance(ref.get("resource"), str) and bool(ref.get("resource")), f"{ctx}: env {ename} resourceFieldRef.resource is required")

    def validate_container_mounts(self, wl, container, ctx):
        mounts = container.get("volumeMounts") or []
        if not isinstance(mounts, list):
            self.error(f"{ctx}: volumeMounts must be a list")
            return
        volumes = wl.setdefault("volumes", None)
        if volumes is None:
            # 在 check_workload_volumes 中预先填好；这里若尚未填，先构造。
            volumes = self.build_volumes(wl)
        seen_paths = set()
        for mount in mounts:
            if not isinstance(mount, dict):
                self.error(f"{ctx}: volumeMount must be a mapping")
                continue
            vname = mount.get("name")
            mpath = mount.get("mountPath")
            if vname not in volumes:
                self.error(f"{ctx}: volumeMount references undefined volume {vname!r}")
                continue
            if not isinstance(mpath, str) or not mpath.startswith("/") or ".." in mpath.split("/"):
                self.error(f"{ctx}: volumeMount {vname} has invalid mountPath {mpath!r}")
                continue
            if mpath in seen_paths:
                self.error(f"{ctx}: duplicate mountPath {mpath}")
            seen_paths.add(mpath)
            volume = volumes[vname]
            sub = mount.get("subPath")
            if sub is not None:
                if not isinstance(sub, str) or not sub or ".." in sub.split("/"):
                    self.error(f"{ctx}: volumeMount {vname} has invalid subPath {sub!r}")
                elif volume["type"] == "configMap":
                    allowed = volume["paths"]
                    self.check(sub in allowed, f"{ctx}: volumeMount {vname} subPath {sub!r} is not a key of ConfigMap/{volume['name']} ({sorted(allowed)[:8]})")
                elif volume["type"] == "secret" and volume["name"] == "ipx-secrets":
                    self.check(sub in self.secret_keys, f"{ctx}: volumeMount {vname} subPath {sub!r} is not a key of Secret ipx-secrets")
                elif volume["type"] == "secret" and volume["name"] == "ipx-edge-tls":
                    self.check(sub in EDGE_TLS_KEYS, f"{ctx}: volumeMount {vname} subPath {sub!r} is not a TLS key")

    def build_volumes(self, wl):
        """解析并校验 pod volumes，返回 {name: normalized}。可重复调用（幂等）。"""
        ctx = wl["ctx"]
        pod = wl["pod"]
        existing = wl.get("volumes")
        if existing is not None:
            return existing
        result = {}
        volumes = pod.get("volumes") or []
        if not isinstance(volumes, list):
            self.error(f"{ctx}: spec.volumes must be a list")
            volumes = []
        for vol in volumes:
            if not isinstance(vol, dict):
                self.error(f"{ctx}: volume entry must be a mapping")
                continue
            vname = vol.get("name")
            vctx = f"{ctx} volume[{vname}]"
            if not isinstance(vname, str) or not DNS11123_LABEL.fullmatch(vname) or len(vname) > 63:
                self.error(f"{vctx}: invalid volume name")
                continue
            if vname in result:
                self.error(f"{vctx}: duplicate volume name")
                continue
            kinds = [k for k in ("configMap", "secret", "persistentVolumeClaim", "emptyDir", "projected", "hostPath", "downwardAPI") if k in vol]
            if len(kinds) != 1:
                self.error(f"{vctx}: volume must define exactly one source (configMap/secret/persistentVolumeClaim/emptyDir), got {kinds}")
                continue
            kind = kinds[0]
            source = vol[kind]
            if kind == "emptyDir":
                self.check(isinstance(source, dict), f"{vctx}: emptyDir must be a mapping")
                result[vname] = {"type": "emptyDir", "name": vname, "paths": set()}
            elif kind == "configMap":
                if not isinstance(source, dict):
                    self.error(f"{vctx}: configMap source must be a mapping")
                    continue
                target = source.get("name")
                cm = self.configmap(target) if isinstance(target, str) else None
                if cm is None:
                    self.error(f"{vctx}: references missing ConfigMap {target!r}")
                    result[vname] = {"type": "configMap", "name": target, "paths": set()}
                    continue
                data = cm.get("data") if isinstance(cm.get("data"), dict) else {}
                paths = set()
                items = source.get("items")
                if items is None:
                    paths = set(data)
                elif not isinstance(items, list):
                    self.error(f"{vctx}: configMap.items must be a list")
                else:
                    for item in items:
                        if not isinstance(item, dict):
                            self.error(f"{vctx}: configMap.items entry must be a mapping")
                            continue
                        key = item.get("key")
                        path = item.get("path", key)
                        if key not in data:
                            self.error(f"{vctx}: configMap item key {key!r} not found in ConfigMap/{target}")
                        elif not isinstance(path, str) or not path or ".." in path.split("/"):
                            self.error(f"{vctx}: configMap item path {path!r} is invalid")
                        else:
                            paths.add(path)
                result[vname] = {"type": "configMap", "name": target, "paths": paths, "data": data, "items": items}
            elif kind == "secret":
                if not isinstance(source, dict):
                    self.error(f"{vctx}: secret source must be a mapping")
                    continue
                target = source.get("secretName")
                if target == "ipx-secrets":
                    known = self.secret_keys
                elif target in EXTERNAL_SECRETS:
                    known = EDGE_TLS_KEYS if target == "ipx-edge-tls" else set()
                else:
                    self.error(f"{vctx}: references unknown Secret {target!r} (allowed: ipx-secrets, {sorted(EXTERNAL_SECRETS)})")
                    result[vname] = {"type": "secret", "name": target, "paths": set()}
                    continue
                items = source.get("items")
                if items is None:
                    paths = set(known)
                elif not isinstance(items, list):
                    self.error(f"{vctx}: secret.items must be a list")
                    paths = set()
                else:
                    paths = set()
                    for item in items:
                        if not isinstance(item, dict):
                            self.error(f"{vctx}: secret.items entry must be a mapping")
                            continue
                        key = item.get("key")
                        path = item.get("path", key)
                        if key not in known:
                            self.error(f"{vctx}: secret item key {key!r} not found in Secret/{target}")
                        elif not isinstance(path, str) or not path or ".." in path.split("/"):
                            self.error(f"{vctx}: secret item path {path!r} is invalid")
                        else:
                            paths.add(path)
                result[vname] = {"type": "secret", "name": target, "paths": paths}
            elif kind == "persistentVolumeClaim":
                if not isinstance(source, dict):
                    self.error(f"{vctx}: persistentVolumeClaim source must be a mapping")
                    continue
                claim = source.get("claimName")
                self.check(claim in self.by_kind.get("PersistentVolumeClaim", {}), f"{vctx}: references missing PersistentVolumeClaim {claim!r}")
                result[vname] = {"type": "pvc", "name": claim, "paths": set()}
            else:
                self.error(f"{vctx}: volume type {kind!r} is not supported by this minimal manifest set (use configMap/secret/persistentVolumeClaim/emptyDir)")
                result[vname] = {"type": kind, "name": vname, "paths": set()}
        wl["volumes"] = result
        return result

    def check_workload_volumes(self):
        for wl in self.workloads:
            wl["volumes"] = None
            self.build_volumes(wl)

    def check_workload_cronjob(self, wl):
        spec, ctx = wl["spec"], wl["ctx"]
        schedule = spec.get("schedule")
        self.check(isinstance(schedule, str) and len(schedule.split()) == 5, f"{ctx}: schedule must be a 5-field cron expression, got {schedule!r}")
        self.check(spec.get("timeZone") == "Etc/UTC", f"{ctx}: timeZone must be explicitly Etc/UTC (schedule is 02:00 UTC), got {spec.get('timeZone')!r}")
        self.check(spec.get("concurrencyPolicy", "Allow") in ("Allow", "Forbid", "Replace"), f"{ctx}: invalid concurrencyPolicy")
        self.check(spec.get("concurrencyPolicy") == "Forbid", f"{ctx}: backup CronJob must set concurrencyPolicy Forbid to avoid overlapping dumps")
        self.check(spec.get("schedule") == "0 2 * * *", f"{ctx}: backup schedule expected 0 2 * * * (02:00 UTC), got {schedule!r}")
        deadline = spec.get("startingDeadlineSeconds")
        self.check(isinstance(deadline, int) and deadline >= 60, f"{ctx}: startingDeadlineSeconds must be >= 60")
        for field in ("successfulJobsHistoryLimit", "failedJobsHistoryLimit"):
            value = spec.get(field)
            self.check(isinstance(value, int) and value >= 0, f"{ctx}: {field} must be a non-negative integer")
        job_template = spec.get("jobTemplate") or {}
        job_spec = job_template.get("spec") or {}
        pod = wl["pod"]
        self.check(pod.get("restartPolicy") == "OnFailure", f"{ctx}: backup pod restartPolicy must be OnFailure, got {pod.get('restartPolicy')!r}")
        self.check(job_spec.get("backoffLimit", 6) >= 0, f"{ctx}: jobTemplate.spec.backoffLimit must be >= 0")

    # ---- 5. Service / PVC / HPA ------------------------------------------- #
    def container_ports_for(self, workload):
        """返回 [(port_name_or_None, containerPort_int)]，来自主容器。"""
        result = []
        pod = workload["pod"]
        for container in pod.get("containers") or []:
            if not isinstance(container, dict):
                continue
            for port in container.get("ports") or []:
                if isinstance(port, dict) and isinstance(port.get("containerPort"), int):
                    result.append((port.get("name"), port["containerPort"]))
        return result

    def matching_workloads(self, selector):
        return [
            wl for wl in self.workloads
            if isinstance(selector, dict) and selector and all(wl["labels"].get(k) == v for k, v in selector.items())
        ]

    def check_services(self):
        for name, doc in self.by_kind.get("Service", {}).items():
            ctx = f"Service/{name}"
            spec = doc.get("spec")
            if not isinstance(spec, dict):
                self.error(f"{ctx}: missing spec")
                continue
            selector = spec.get("selector")
            matched = self.matching_workloads(selector) if isinstance(selector, dict) else []
            if not isinstance(selector, dict) or not selector:
                self.error(f"{ctx}: selector must be a non-empty mapping")
            elif not matched:
                self.error(f"{ctx}: selector {selector!r} matches no workload pod labels")
            all_ports = [p for wl in matched for p in self.container_ports_for(wl)]
            all_numbers = {num for _, num in all_ports}
            all_names = {pn for pn, _ in all_ports if pn}
            ports = spec.get("ports")
            if not isinstance(ports, list) or not ports:
                self.error(f"{ctx}: spec.ports must be a non-empty list")
                continue
            seen_ports, seen_names = set(), set()
            for port in ports:
                if not isinstance(port, dict):
                    self.error(f"{ctx}: port entry must be a mapping")
                    continue
                pnum = port.get("port")
                if not isinstance(pnum, int) or isinstance(pnum, bool) or not (1 <= pnum <= 65535):
                    self.error(f"{ctx}: invalid service port {pnum!r}")
                    continue
                if pnum in seen_ports:
                    self.error(f"{ctx}: duplicate service port {pnum}")
                seen_ports.add(pnum)
                pname = port.get("name")
                if pname is not None:
                    if not is_valid_port_name(pname):
                        self.error(f"{ctx}: invalid service port name {pname!r}")
                    elif pname in seen_names:
                        self.error(f"{ctx}: duplicate service port name {pname!r}")
                    seen_names.add(pname)
                self.check(port.get("protocol", "TCP") in ("TCP", "UDP", "SCTP"), f"{ctx}: unsupported protocol {port.get('protocol')!r}")
                target = port.get("targetPort", pnum)
                if isinstance(target, str):
                    if not target:
                        self.error(f"{ctx}: port {pnum} has empty targetPort name")
                    elif target not in all_names:
                        self.error(f"{ctx}: port {pnum} targetPort name {target!r} not found on matched pods (have names {sorted(all_names)})")
                elif isinstance(target, int) and not isinstance(target, bool):
                    if matched and target not in all_numbers:
                        self.error(f"{ctx}: port {pnum} targetPort {target} not found on matched pods (have {sorted(all_numbers)})")
                else:
                    self.error(f"{ctx}: port {pnum} has invalid targetPort {target!r}")

    def check_pvcs(self):
        valid_modes = {"ReadWriteOnce", "ReadOnlyMany", "ReadWriteMany", "ReadWriteOncePod"}
        for name, doc in self.by_kind.get("PersistentVolumeClaim", {}).items():
            ctx = f"PersistentVolumeClaim/{name}"
            spec = doc.get("spec")
            if not isinstance(spec, dict):
                self.error(f"{ctx}: missing spec")
                continue
            modes = spec.get("accessModes")
            if not isinstance(modes, list) or not modes:
                self.error(f"{ctx}: spec.accessModes must be a non-empty list")
            else:
                for mode in modes:
                    self.check(mode in valid_modes, f"{ctx}: unsupported accessMode {mode!r}")
            resources = spec.get("resources") or {}
            requests = resources.get("requests") if isinstance(resources, dict) else None
            storage = requests.get("storage") if isinstance(requests, dict) else None
            parsed = parse_memory(storage) if storage is not None else None
            self.check(parsed is not None and parsed > 0, f"{ctx}: spec.resources.requests.storage must be a positive size, got {storage!r}")
            if "storageClassName" in spec:
                self.check(isinstance(spec["storageClassName"], str) and bool(spec["storageClassName"].strip()), f"{ctx}: storageClassName must be a non-empty string when set")
            if "volumeName" in spec:
                self.check(isinstance(spec["volumeName"], str) and bool(spec["volumeName"]), f"{ctx}: volumeName must be non-empty when set")

    def check_hpas(self):
        for name, doc in self.by_kind.get("HorizontalPodAutoscaler", {}).items():
            ctx = f"HorizontalPodAutoscaler/{name}"
            self.check(doc.get("apiVersion") == "autoscaling/v2", f"{ctx}: apiVersion must be autoscaling/v2, got {doc.get('apiVersion')!r}")
            spec = doc.get("spec")
            if not isinstance(spec, dict):
                self.error(f"{ctx}: missing spec")
                continue
            ref = spec.get("scaleTargetRef")
            if not isinstance(ref, dict):
                self.error(f"{ctx}: missing scaleTargetRef")
            else:
                target_name = ref.get("name")
                target = self.get(ref.get("kind", ""), target_name) if isinstance(target_name, str) else None
                self.check(ref.get("apiVersion", "").startswith("apps/"), f"{ctx}: scaleTargetRef.apiVersion must be apps/*")
                self.check(ref.get("kind") == "Deployment", f"{ctx}: scaleTargetRef.kind must be Deployment, got {ref.get('kind')!r}")
                self.check(target is not None, f"{ctx}: scaleTargetRef references missing Deployment {target_name!r}")
                if target is not None:
                    replicas = ((target.get("spec") or {}).get("replicas", 1))
                    min_r, max_r = spec.get("minReplicas", 1), spec.get("maxReplicas")
                    self.check(isinstance(min_r, int) and min_r >= 1, f"{ctx}: minReplicas must be >= 1")
                    self.check(isinstance(max_r, int) and max_r >= min_r, f"{ctx}: maxReplicas must be an integer >= minReplicas")
                    if isinstance(min_r, int) and isinstance(max_r, int):
                        self.check(min_r <= replicas <= max_r, f"{ctx}: Deployment/{target_name} replicas={replicas} outside HPA range [{min_r}, {max_r}]")
            metrics = spec.get("metrics")
            if not isinstance(metrics, list) or not metrics:
                self.error(f"{ctx}: spec.metrics must be a non-empty list")
            else:
                for metric in metrics:
                    if not isinstance(metric, dict):
                        self.error(f"{ctx}: metric entry must be a mapping")
                        continue
                    mtype = metric.get("type")
                    if mtype == "Resource":
                        resource = metric.get("resource") or {}
                        target = resource.get("target") or {}
                        self.check(resource.get("name") in ("cpu", "memory"), f"{ctx}: resource metric name must be cpu/memory")
                        self.check(target.get("type") == "Utilization" and isinstance(target.get("averageUtilization"), int) and 1 <= target["averageUtilization"] <= 100, f"{ctx}: resource metric target must be Utilization with averageUtilization in 1..100")
                    elif mtype in ("Pods", "Object", "External", "ContainerResource"):
                        pass
                    else:
                        self.error(f"{ctx}: unsupported metric type {mtype!r}")

    # ---- 6. 具体工作负载契约 ---------------------------------------------- #
    @staticmethod
    def main_container(wl):
        for container in wl["pod"].get("containers") or []:
            if isinstance(container, dict):
                return container
        return {}

    @staticmethod
    def env_map(container):
        result = {}
        for item in container.get("env") or []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                result[item["name"]] = item
        return result

    def expect_env_value(self, ctx, env, name, value):
        item = env.get(name)
        if item is None:
            self.error(f"{ctx}: missing env {name}")
        elif item.get("value") != value:
            self.error(f"{ctx}: env {name} must be {value!r}, got {item.get('value')!r}")

    def expect_env_ref(self, ctx, env, name, source, target, key):
        item = env.get(name)
        if item is None:
            self.error(f"{ctx}: missing env {name}")
            return
        vf = item.get("valueFrom") if isinstance(item.get("valueFrom"), dict) else {}
        ref = vf.get(source) if isinstance(vf.get(source), dict) else {}
        if not ref:
            self.error(f"{ctx}: env {name} must come from {source}")
            return
        self.check(ref.get("name") == target, f"{ctx}: env {name} {source}.name must be {target!r}, got {ref.get('name')!r}")
        self.check(ref.get("key") == key, f"{ctx}: env {name} {source}.key must be {key!r}, got {ref.get('key')!r}")

    def volume_by(self, wl, kind, name_field, name):
        for volume in (wl["pod"].get("volumes") or []):
            if isinstance(volume, dict) and isinstance(volume.get(kind), dict) and volume[kind].get(name_field) == name:
                return volume
        return None

    def mount_for(self, wl, volume_name):
        result = []
        for container in wl["pod"].get("containers") or []:
            if not isinstance(container, dict):
                continue
            for mount in container.get("volumeMounts") or []:
                if isinstance(mount, dict) and mount.get("name") == volume_name:
                    result.append((container, mount))
        return result

    def check_workload_contracts(self):
        for wl in self.workloads:
            kind, name, ctx = wl["kind"], wl["name"], wl["ctx"]
            container = self.main_container(wl)
            env = self.env_map(container)
            pod = wl["pod"]
            cctx = f"{ctx} container[{container.get('name')}]"
            if (kind, name) == ("Deployment", "api"):
                env_from = container.get("envFrom") or []
                cm_refs = {i.get("configMapRef", {}).get("name") for i in env_from if isinstance(i, dict)}
                secret_refs = {i.get("secretRef", {}).get("name") for i in env_from if isinstance(i, dict)}
                self.check("ipx-config" in cm_refs, f"{cctx}: api must read ipx-config via envFrom")
                self.check("ipx-secrets" in secret_refs, f"{cctx}: api must read ipx-secrets via envFrom (IPX_DATABASE_URL / RABBITMQ_URL / IPX_INTERNAL_HMAC_SECRET ...)")
                self.check(self.mount_for(wl, "data") and any(m.get("mountPath") == "/app/data" for _, m in self.mount_for(wl, "data")), f"{cctx}: api must mount a writable volume at /app/data (IPX_PLUGIN_DATA_DIR)")
                self.check(any(m.get("mountPath") == "/var/lib/ipx/workspaces" for _, m in self.mount_for(wl, "workspaces")), f"{cctx}: api must mount workspaces at /var/lib/ipx/workspaces (IPX_WORKSPACE_ROOT)")
                self.check(not any((c.get("name") == "migrate") for c in (pod.get("initContainers") or []) if isinstance(c, dict)), f"{cctx}: fake migrate initContainer must not exist; migrations are owned by Job/ipx-migrate and identity Flyway")
            elif (kind, name) == ("Deployment", "identity"):
                self.expect_env_value(cctx, env, "DATABASE_URL", "jdbc:postgresql://postgres.ipx.svc.cluster.local:5432/ipx")
                self.expect_env_value(cctx, env, "DATABASE_USER", "ipx_app")
                self.expect_env_ref(cctx, env, "DATABASE_PASSWORD", "secretKeyRef", "ipx-secrets", "IPX_DB_APP_PASSWORD")
                self.expect_env_ref(cctx, env, "IPX_JWT_SECRET", "secretKeyRef", "ipx-secrets", "IPX_JWT_SECRET")
                self.expect_env_ref(cctx, env, "IPX_INTERNAL_HMAC_SECRET", "secretKeyRef", "ipx-secrets", "IPX_INTERNAL_HMAC_SECRET")
                self.check(not container.get("envFrom"), f"{cctx}: identity should not read the whole ipx-config/ipx-secrets; use explicit env refs")
            elif (kind, name) == ("Deployment", "mcp-server"):
                env_from = container.get("envFrom") or []
                cm_refs = {i.get("configMapRef", {}).get("name") for i in env_from if isinstance(i, dict)}
                secret_refs = {i.get("secretRef", {}).get("name") for i in env_from if isinstance(i, dict)}
                self.check("ipx-config" in cm_refs, f"{cctx}: mcp-server must read ipx-config via envFrom")
                self.check("ipx-secrets" in secret_refs, f"{cctx}: mcp-server must read ipx-secrets via envFrom (IPX_DATABASE_URL / IPX_INTERNAL_HMAC_SECRET)")
            elif (kind, name) == ("Deployment", "postgres"):
                self.expect_env_value(cctx, env, "POSTGRES_USER", "ipx")
                self.expect_env_value(cctx, env, "POSTGRES_DB", "ipx")
                self.expect_env_ref(cctx, env, "POSTGRES_PASSWORD", "secretKeyRef", "ipx-secrets", "POSTGRES_PASSWORD")
                self.expect_env_value(cctx, env, "IPX_DB_APP_USER", "ipx_app")
                self.expect_env_ref(cctx, env, "IPX_DB_APP_PASSWORD", "secretKeyRef", "ipx-secrets", "IPX_DB_APP_PASSWORD")
                self.expect_env_value(cctx, env, "PGDATA", "/var/lib/postgresql/data/pgdata")
                self.check(self.mount_for(wl, "data") and any(m.get("mountPath") == "/var/lib/postgresql/data" for _, m in self.mount_for(wl, "data")), f"{cctx}: postgres must mount persistent data at /var/lib/postgresql/data")
                init_vol = self.volume_by(wl, "configMap", "name", "ipx-postgres-init")
                self.check(init_vol is not None, f"{cctx}: postgres must mount ConfigMap ipx-postgres-init for first-boot role creation")
                if init_vol is not None:
                    mounts = self.mount_for(wl, init_vol.get("name"))
                    self.check(any(m.get("mountPath") == "/docker-entrypoint-initdb.d" for _, m in mounts), f"{cctx}: ipx-postgres-init must be mounted at /docker-entrypoint-initdb.d")
                    items = (init_vol.get("configMap") or {}).get("items")
                    self.check(isinstance(items, list) and any(isinstance(i, dict) and i.get("key") == "01-create-app-role.sh" for i in items), f"{cctx}: ipx-postgres-init volume must mount key 01-create-app-role.sh")
                self.check(pod.get("terminationGracePeriodSeconds", 30) >= 30, f"{cctx}: postgres terminationGracePeriodSeconds should allow clean shutdown (>=30)")
            elif (kind, name) == ("Deployment", "redis"):
                cmd = container.get("command") or []
                joined = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
                self.check("redis-server" in joined and "--appendonly" in joined, f"{cctx}: redis must run with --appendonly yes for persistence on the PVC")
                self.check(self.mount_for(wl, "data") and any(m.get("mountPath") == "/data" for _, m in self.mount_for(wl, "data")), f"{cctx}: redis must mount its PVC at /data")
            elif (kind, name) == ("Deployment", "qdrant"):
                self.expect_env_value(cctx, env, "QDRANT__STORAGE__STORAGE_PATH", "/qdrant/storage")
                self.check(self.mount_for(wl, "data") and any(m.get("mountPath") == "/qdrant/storage" for _, m in self.mount_for(wl, "data")), f"{cctx}: qdrant must mount its PVC at /qdrant/storage")
                self.check((pod.get("nodeSelector") or {}).get("kubernetes.io/arch") is None, f"{cctx}: qdrant must not be arch-restricted")
            elif (kind, name) == ("Deployment", "rabbitmq"):
                self.expect_env_value(cctx, env, "RABBITMQ_DEFAULT_USER", "ipx")
                self.expect_env_ref(cctx, env, "RABBITMQ_DEFAULT_PASS", "secretKeyRef", "ipx-secrets", "RABBITMQ_PASSWORD")
                rabbit_node = env.get("RABBITMQ_NODENAME", {}).get("value") if isinstance(env.get("RABBITMQ_NODENAME"), dict) else None
                self.check(rabbit_node == "rabbit@localhost", f"{cctx}: RABBITMQ_NODENAME must be rabbit@localhost for the single-node Deployment (mnesia dir is node-name keyed); got {rabbit_node!r}")
                self.check(self.mount_for(wl, "data") and any(m.get("mountPath") == "/var/lib/rabbitmq" for _, m in self.mount_for(wl, "data")), f"{cctx}: rabbitmq must mount its PVC at /var/lib/rabbitmq")
            elif (kind, name) == ("Deployment", "clamav"):
                self.check((pod.get("nodeSelector") or {}).get("kubernetes.io/arch") == "amd64", f"{cctx}: official clamav/clamav image is amd64-only; pod must select kubernetes.io/arch=amd64")
                self.check(self.mount_for(wl, "db") and any(m.get("mountPath") == "/var/lib/clamav" for _, m in self.mount_for(wl, "db")), f"{cctx}: clamav must mount its PVC at /var/lib/clamav")
                self.check(pod.get("securityContext", {}).get("runAsNonRoot") is not True, f"{cctx}: clamav image /init needs root; do not force runAsNonRoot")
            elif (kind, name) == ("Deployment", "otel-collector"):
                self.check(self.volume_by(wl, "configMap", "name", "ipx-otel-collector-config") is not None, f"{cctx}: otel-collector must mount ConfigMap ipx-otel-collector-config")
                self.check(self.mount_for(wl, "config") and any(m.get("mountPath") == "/etc/otelcol-contrib/config.yaml" for _, m in self.mount_for(wl, "config")), f"{cctx}: otel-collector config must be mounted at /etc/otelcol-contrib/config.yaml")
            elif (kind, name) == ("Job", "ipx-migrate"):
                self.check(container.get("args") == ["migrate"], f"{cctx}: flyway job args must be ['migrate'], got {container.get('args')!r}")
                self.expect_env_value(cctx, env, "FLYWAY_URL", "jdbc:postgresql://postgres.ipx.svc.cluster.local:5432/ipx")
                self.expect_env_value(cctx, env, "FLYWAY_USER", "ipx")
                self.expect_env_ref(cctx, env, "FLYWAY_PASSWORD", "secretKeyRef", "ipx-secrets", "POSTGRES_PASSWORD")
                self.expect_env_value(cctx, env, "FLYWAY_LOCATIONS", "filesystem:/flyway/sql")
                self.expect_env_value(cctx, env, "FLYWAY_BASELINE_ON_MIGRATE", "true")
                self.check(pod.get("restartPolicy") == "Never", f"{cctx}: migration Job pod restartPolicy must be Never, got {pod.get('restartPolicy')!r}")
                mig_vol = self.volume_by(wl, "configMap", "name", "ipx-migrations")
                self.check(mig_vol is not None, f"{cctx}: flyway job must mount ConfigMap ipx-migrations")
                if mig_vol is not None:
                    mounts = self.mount_for(wl, mig_vol.get("name"))
                    self.check(any(m.get("mountPath") == "/flyway/sql" for _, m in mounts), f"{cctx}: ipx-migrations must be mounted at /flyway/sql")
                    self.check(all(m.get("readOnly") is True for _, m in mounts), f"{cctx}: ipx-migrations mount should be readOnly")
            elif (kind, name) == ("CronJob", "ipx-backup"):
                self.check(self.volume_by(wl, "persistentVolumeClaim", "claimName", "ipx-backups") is not None, f"{cctx}: backup CronJob must mount PVC ipx-backups")
                self.check(any(m.get("mountPath") == "/backups" for _, m in self.mount_for(wl, "backups")), f"{cctx}: ipx-backups must be mounted at /backups")
                self.check(pod.get("securityContext", {}).get("runAsNonRoot") is True and pod.get("securityContext", {}).get("runAsUser", 0) > 0, f"{cctx}: backup pod must run as non-root (postgres image uid 70)")
                self.expect_env_value(cctx, env, "PGHOST", "postgres.ipx.svc.cluster.local")
                self.expect_env_value(cctx, env, "PGPORT", "5432")
                self.expect_env_value(cctx, env, "PGUSER", "ipx")
                self.expect_env_value(cctx, env, "PGDATABASE", "ipx")
                self.expect_env_ref(cctx, env, "PGPASSWORD", "secretKeyRef", "ipx-secrets", "POSTGRES_PASSWORD")
                script = ""
                for field in ("command", "args"):
                    group = container.get(field)
                    if isinstance(group, list):
                        script += "\n" + "\n".join(a for a in group if isinstance(a, str))
                for needle, label in (
                    ("set -euo pipefail", "strict shell mode"),
                    ("pg_dump -Fc --no-owner", "pg_dump custom format without ownership (restore as other role)"),
                    ("pg_restore --list", "backup verification with pg_restore --list"),
                    ("sha256sum", "sha256 checksum"),
                    ("find /backups", "retention cleanup under /backups"),
                    ("-mtime +14", "14-day retention"),
                    ("-delete", "retention deletion"),
                    ("trap", "cleanup of partial files on failure"),
                ):
                    self.check(needle in script, f"{cctx}: backup script must include {label} ({needle!r})")
                self.check("ipx-*.dump" in script or "ipx-" in script, f"{cctx}: backup script should name dumps ipx-<timestamp>.dump")
                self.check("-Fp" not in script, f"{cctx}: backup must not use plain-text pg_dump; use -Fc custom format")
                self.check("--no-owner" in script, f"{cctx}: backup must pass --no-owner to pg_dump")
                self.check("PGPASSWORD" not in script, f"{cctx}: backup script must not hardcode PGPASSWORD; use env secretKeyRef")

    # ---- 7. 引用扫描 / compose 基线 --------------------------------------- #
    def check_dns_refs(self):
        services = self.by_kind.get("Service", {})
        service_ports = {}
        for sname, sdoc in services.items():
            ports = (sdoc.get("spec") or {}).get("ports") or []
            service_ports[sname] = {p.get("port") for p in ports if isinstance(p, dict)}
        seen = set()
        sources = []
        for cm_name, doc in self.by_kind.get("ConfigMap", {}).items():
            data = doc.get("data") if isinstance(doc.get("data"), dict) else {}
            for key, value in data.items():
                if isinstance(value, str):
                    sources.append((f"ConfigMap/{cm_name} key {key}", value))
        for wl, container, role in self.all_containers():
            cname = container.get("name")
            ctx = f"{wl['ctx']} container[{cname}]"
            for item in container.get("env") or []:
                if isinstance(item, dict) and isinstance(item.get("value"), str):
                    sources.append((f"{ctx} env {item.get('name')}", item["value"]))
            for field in ("command", "args"):
                group = container.get(field)
                if isinstance(group, list):
                    for part in group:
                        if isinstance(part, str):
                            sources.append((f"{ctx} {field}", part))
        for source, text in sources:
            for match in DNS_REF.finditer(text):
                host, port = match.group(1), match.group(2)
                key = (source, host, port)
                if key in seen:
                    continue
                seen.add(key)
                if host not in services:
                    self.error(f"{source}: references {host}.ipx.svc.cluster.local but Service/{host} does not exist")
                elif port is not None and int(port) not in service_ports.get(host, set()):
                    self.error(f"{source}: references {host}.ipx.svc.cluster.local:{port} but Service/{host} exposes ports {sorted(p for p in service_ports.get(host, set()) if isinstance(p, int))}")
        self.check(bool(seen), "no in-cluster service references were found to validate (expected qdrant/redis/postgres/etc.)")

    def check_compose_parity(self):
        path = self.root / COMPOSE_FILE
        docs, err = load_yaml_docs(path)
        if err or not docs:
            self.error(f"{self.rel(path)}: cannot load compose baseline: {err or 'empty'}")
            return
        compose = docs[0]
        services = compose.get("services") if isinstance(compose, dict) else None
        if not isinstance(services, dict):
            self.error(f"{self.rel(path)}: services mapping missing")
            return
        expected = self.expected_images()
        for compose_name, wl_key in COMPOSE_PARITY.items():
            service = services.get(compose_name)
            if not isinstance(service, dict) or not isinstance(service.get("image"), str):
                self.error(f"{self.rel(path)} service {compose_name}: missing pinned image baseline for k8s parity")
                continue
            compose_image = service["image"].split("@")[0]
            c_repo, c_tag, _ = split_image(compose_image)
            if c_tag is None or c_tag == "latest" or not re.search(r"\d", c_tag):
                self.error(f"{self.rel(path)} service {compose_name}: image {compose_image!r} is not pinned; k8s parity impossible")
                continue
            manifest_image = expected.get(wl_key)
            if manifest_image is None:
                continue
            m_repo, m_tag, _ = split_image(manifest_image)
            pair = f"{self.rel(path)} {compose_name}={compose_image} vs k8s {manifest_image}"
            if m_repo != c_repo:
                self.error(f"{pair}: image repository drift")
                continue
            self.check(
                version_is_compatible(m_tag, c_tag),
                f"{pair}: k8s tag {m_tag!r} is not equal to / more specific than compose baseline version {c_tag!r}",
            )

    # ---- 8. Secret 引用完备性 --------------------------------------------- #
    def check_secret_refs(self):
        """所有 secretKeyRef / envFrom.secretRef / secret volume 已在通用检查中处理；
        这里确认模板里没有从未被工作负载使用的死键（可提醒遗漏接线）。"""
        used = set()
        for wl, container, role in self.all_containers():
            for item in container.get("envFrom") or []:
                if isinstance(item, dict) and isinstance(item.get("secretRef"), dict) and item["secretRef"].get("name") == "ipx-secrets":
                    used.update(self.secret_keys)
            for item in container.get("env") or []:
                if not isinstance(item, dict):
                    continue
                vf = item.get("valueFrom") if isinstance(item.get("valueFrom"), dict) else {}
                ref = vf.get("secretKeyRef") if isinstance(vf.get("secretKeyRef"), dict) else {}
                if ref.get("name") == "ipx-secrets" and isinstance(ref.get("key"), str):
                    used.add(ref["key"])
        for wl in self.workloads:
            for volume in wl["pod"].get("volumes") or []:
                if isinstance(volume, dict) and isinstance(volume.get("secret"), dict) and volume["secret"].get("secretName") == "ipx-secrets":
                    items = volume["secret"].get("items")
                    if items is None:
                        used.update(self.secret_keys)
                    else:
                        for item in items:
                            if isinstance(item, dict) and isinstance(item.get("key"), str):
                                used.add(item["key"])
        for key in sorted(self.secret_keys - used):
            self.error(f"{SECRET_EXAMPLE_FILE}: Secret key {key!r} is never referenced by any workload (dead key or forgotten wiring)")
        # TLS Secret 必须有 volume 使用，否则 edge 起不来。
        tls_used = False
        for wl in self.workloads:
            for volume in wl["pod"].get("volumes") or []:
                if isinstance(volume, dict) and isinstance(volume.get("secret"), dict) and volume["secret"].get("secretName") == "ipx-edge-tls":
                    tls_used = True
        self.check(tls_used, "Secret ipx-edge-tls is not mounted by any workload (edge TLS would fail)")

    # ---- 运行 ------------------------------------------------------------- #
    def run(self):
        self.versions["project"] = self.read_project_version()
        self.load()
        self.load_secret_template()
        self.check_required_objects()
        self.check_images()
        self.check_migrations_sync()
        self.check_pinned_sync_files()
        self.check_configmaps()
        self.check_workload_volumes()
        self.check_workloads()
        self.check_workload_contracts()
        self.check_services()
        self.check_pvcs()
        self.check_hpas()
        self.check_dns_refs()
        self.check_secret_refs()
        self.check_compose_parity()
        return not self.errors


def API_APPLY_DIR(path: Path) -> bool:
    """顶层 apply 目录下的清单（examples/ 子目录除外）。"""
    return path.parent.name == "k8s"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="repository root (default: this script's repo)")
    parser.add_argument("--verbose", action="store_true", help="print per-check progress counts")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not (root / K8S_DIR).is_dir():
        print(f"FAIL: {root / K8S_DIR} does not exist (use --root pointing at the repository)", file=sys.stderr)
        return 2
    validator = Validator(root)
    ok = validator.run()
    stats = validator.stats
    summary = (
        f"{stats['files']} files, {stats['objects']} objects "
        f"({stats['deployments']} Deployments, {stats['services']} Services, {stats['pvcs']} PVCs, "
        f"{stats['configmaps']} ConfigMaps, {stats['jobs']} Job, {stats['cronjobs']} CronJob, {stats['hpas']} HPA), "
        f"{stats['containers']} containers, {validator.checks} checks, "
        f"{stats.get('migrations', 0)} migrations"
    )
    if not ok:
        print(f"FAIL: k8s manifest validation found {len(validator.errors)} problem(s)", file=sys.stderr)
        for error in validator.errors:
            print(f"FAIL: {error}", file=sys.stderr)
        print(f"FAIL: {summary}", file=sys.stderr)
        return 1
    print(f"PASS: k8s manifests are self-consistent ({summary})")
    if args.verbose:
        print("  checked: strict YAML, required objects, image pins, compose parity, config/secret refs,")
        print("  service selectors/ports, DNS refs, PVCs, HPA, probes, resources, security contexts,")
        print("  migrations/init/otel sync, secret template & key coverage, backup/migration contracts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
