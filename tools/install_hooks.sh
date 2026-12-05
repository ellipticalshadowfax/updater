#!/bin/sh
# Install a pre-push hook that audits what is about to be pushed for personal or private details.
set -e
root=$(git rev-parse --show-toplevel)
hook="$root/.git/hooks/pre-push"
cat > "$hook" <<'EOF'
#!/bin/sh
# Installed by tools/install_hooks.sh: audit pushed commits for PII (see AGENTS.md).
py=${PYTHON:-python3}
zero=0000000000000000000000000000000000000000
status=0
while read local_ref local_sha remote_ref remote_sha; do
    [ "$local_sha" = "$zero" ] && continue
    if [ "$remote_sha" = "$zero" ]; then range="$local_sha"; else range="$remote_sha..$local_sha"; fi
    "$py" "$(git rev-parse --show-toplevel)/tools/audit_pii.py" --range "$range" || status=1
done
[ $status -eq 0 ] || { echo "push blocked: fix the findings above (or review them, then push with --no-verify)" >&2; exit 1; }
EOF
chmod +x "$hook"
echo "installed $hook"
