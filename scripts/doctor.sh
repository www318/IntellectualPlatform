#!/usr/bin/env bash
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
errors=0

check_command() {
  local command_name="$1" required="$2"
  if command -v "$command_name" >/dev/null 2>&1; then
    printf 'OK      %-12s %s\n' "$command_name" "$(command -v "$command_name")"
  elif [[ "$required" == "yes" ]]; then
    printf 'MISSING %-12s required for the current baseline\n' "$command_name"
    errors=$((errors + 1))
  else
    printf 'OPTIONAL %-11s not installed\n' "$command_name"
  fi
}

printf 'IPX Engineering Doctor\nRepository: %s\n\n' "$ROOT"
check_command python3 yes
check_command go yes
check_command java yes
check_command docker yes
check_command cargo no
check_command cmake no

if [[ -f .env ]]; then printf 'OK      %-12s present\n' '.env'; else printf 'NOTICE  %-12s missing; cp .env.example .env\n' '.env'; fi
if docker compose version >/dev/null 2>&1; then
  printf 'OK      %-12s available\n' 'compose'
  if docker info >/dev/null 2>&1; then printf 'OK      %-12s reachable\n' 'Docker daemon'; else printf 'BLOCKED %-12s not reachable; start Docker Desktop\n' 'Docker daemon'; fi
else
  printf 'BLOCKED %-12s unavailable\n' 'docker compose'
fi

python3 --version
go version
java -version 2>&1 | head -n 1
if (( errors > 0 )); then exit 1; fi
printf '\nBaseline tools are present. Use `python3 scripts/validate_contracts.py` to validate API and event contracts.\n'
