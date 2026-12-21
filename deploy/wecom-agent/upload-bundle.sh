# Upload through the caller's ssh_release function. Each attempt resumes from
# the size confirmed by the receiver, so it can reuse the same local archive.
upload_release_bundle() {
  local bundle=$1 remote_bundle=$2 total offset size_command append_command attempt
  total=$(wc -c < "$bundle") || return 1
  printf -v size_command 'stat -c %%s -- %q' "$remote_bundle"

  for attempt in 1 2 3 4 5; do
    if offset=$(ssh_release "$size_command" </dev/null) && [[ "$offset" =~ ^[0-9]+$ ]]; then
      if (( offset > total )); then
        echo "Remote release bundle is larger than the local archive." >&2
        return 1
      fi
      echo "Uploading release bundle (attempt $attempt/5, $offset/$((total)) bytes already received)."
      printf -v append_command 'test "$(stat -c %%s -- %q)" = %q && cat >> %q' \
        "$remote_bundle" "$offset" "$remote_bundle"
      if tail -c "+$((offset + 1))" "$bundle" | ssh_release "$append_command"; then
        return 0
      fi
    fi
    if (( attempt < 5 )); then
      echo "Release bundle upload interrupted. Retrying in $((attempt * 2)) seconds." >&2
      sleep "$((attempt * 2))"
    fi
  done

  echo "Release bundle upload failed after 5 attempts." >&2
  return 1
}
