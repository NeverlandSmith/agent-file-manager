#!/bin/sh
set -eu
base=$(CDPATH='' cd -P -- "$(dirname "$0")" && pwd)
for python in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if "$python" -IB -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        exec "$python" -IB "$base/install.py" "$@"
    fi
done
printf '%s\n' '需要 Python 3.9 或更高版本。请从 https://www.python.org/downloads/macos/ 安装后重试。' >&2
exit 1
