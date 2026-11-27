#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v protoc >/dev/null || { echo 'protoc is required (Protocol Buffers compiler 3.21+)' >&2; exit 2; }
command -v protoc-gen-go >/dev/null || { echo 'install protoc-gen-go with go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.5' >&2; exit 2; }
command -v protoc-gen-go-grpc >/dev/null || { echo 'install protoc-gen-go-grpc with go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.5.1' >&2; exit 2; }
python3 -c 'import grpc_tools' >/dev/null 2>&1 || { echo 'install grpcio-tools from requirements-dev.txt' >&2; exit 2; }
mkdir -p "$ROOT/packages/proto/gen/go" "$ROOT/packages/proto/gen/python"
while IFS= read -r proto; do
  protoc -I "$ROOT/proto" --go_out="$ROOT/packages/proto/gen/go" --go_opt=paths=source_relative --go-grpc_out="$ROOT/packages/proto/gen/go" --go-grpc_opt=paths=source_relative "$proto"
  python3 -m grpc_tools.protoc -I "$ROOT/proto" --python_out="$ROOT/packages/proto/gen/python" --grpc_python_out="$ROOT/packages/proto/gen/python" "$proto"
done < <(find "$ROOT/proto" -type f -name '*.proto' | sort)
echo 'Generated Go and Python protobuf/gRPC bindings.'
