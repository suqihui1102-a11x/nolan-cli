#!/usr/bin/env bash
set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
    printf '%s\n' 'Nolan needs uv. Install it first: https://docs.astral.sh/uv/' >&2
    exit 1
fi

printf '%s\n' 'Setting up Nolan CLI ...' >&2
uv tool install --upgrade git+https://github.com/suqihui1102-a11x/nolan-cli.git >&2
# 首次安装时，uv 的可执行目录可能尚未加入 PATH。
bin_dir="$(uv tool dir --bin)"
"$bin_dir/nolan" banner >&2
if [[ "$(command -v nolan || true)" != "$bin_dir/nolan" ]]; then
    printf 'Add Nolan to your PATH with: export PATH=%q:"$PATH"\n' "$bin_dir" >&2
fi
printf '\n%s\n' 'Ready on set. Your first take:' >&2
printf '  %-16s %s\n' \
    'nolan init'   'Create an isolated workspace (use --skip-orca for local work).' \
    'nolan doctor' 'Check tools and isolation.' \
    'nolan banner' 'Roll the opening credits again.' >&2
