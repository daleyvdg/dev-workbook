#!/usr/bin/env bash
# Tests for hooks/log-command.sh (UserPromptSubmit): it speaks when the prompt holds `/log-work` as a
# word of its own, and stays silent otherwise. It fails open on bad input.

. "$(dirname "$0")/lib.sh"

printf '\033[1mlog-command.sh\033[0m\n'

HOOK="$HOOKS/log-command.sh"

# prompt_json <prompt> — a UserPromptSubmit payload carrying the prompt.
# jq when present, else python3, so the python-only cases below do not depend on jq.
# Git Bash rewrites an argument that looks like a path (/log-work) for a Windows program such as
# jq.exe or python.exe; the hook's real input comes on stdin, which it never touches, so neither
# may the test's. The variables are inert elsewhere.
prompt_json() {
  if command -v jq >/dev/null 2>&1; then
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' \
      jq -cn --arg p "$1" '{hook_event_name: "UserPromptSubmit", prompt: $p}'
  else
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' \
      python3 -c 'import json,sys; print(json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": sys.argv[1]}))' "$1"
  fi
}

# run_prompt <prompt> — runs the hook on the payload; sets HOOK_OUT (stdout) and HOOK_RC.
run_prompt() {
  HOOK_OUT="$(prompt_json "$1" | bash "$HOOK" 2>/dev/null)"
  HOOK_RC=$?
}

speaks() { # prompt, name
  run_prompt "$1"
  assert_eq 0 "$HOOK_RC" "$2: exit 0"
  assert_contains "$HOOK_OUT" 'dev-workbook:log-work' "$2: tells the agent to run the log-work skill"
}

silent() { # prompt, name
  run_prompt "$1"
  assert_eq 0 "$HOOK_RC" "$2: exit 0"
  assert_empty "$HOOK_OUT" "$2: silent"
}

section 'It speaks when /log-work is a word of its own'

speaks '/log-work' 'alone'
speaks 'do task A, then /log-work, then task B' 'mid-prompt'
speaks 'finish the fix and /log-work' 'at the end'
speaks '/log-work then carry on' 'at the start'
speaks 'ok /log-work.' 'before a full stop'
speaks '(/log-work)' 'in parentheses'
speaks '"/log-work"' 'in double quotes'
speaks 'do A
/log-work
do B' 'on its own line of a multi-line prompt'
speaks 'first line
then /log-work, then more' 'mid-line in a multi-line prompt'
speaks 'see the block
```
code
```
and now /log-work' 'after a closed fenced block'
speaks '/log-work?' 'before a question mark'
speaks '/log-work)' 'before a closing bracket'
speaks 'then /log-work: covers A' 'before a colon'
speaks 'A; /log-work; B' 'between semicolons'
speaks 'ok /log-work. Then B' 'before a full stop and a new sentence'
speaks "$(printf 'do A\r\n/log-work\r\ndo B')" 'on a CRLF line'
speaks "$(printf 'do A\n/log-work\n')" 'with a trailing newline'
speaks '-x then /log-work' 'in a prompt that starts with a dash'
speaks 'café /log-work' 'after a non-ASCII word and a space'
speaks 'x é/log-work y' 'right after a non-ASCII letter (byte-wise match)'
speaks '```npm test``` then fix it
then /log-work' 'after a one-line ```inline``` snippet, which is not a fence'
speaks 'run ```x``` /log-work' 'on the same line as a one-line snippet'
speaks 'see
    ```
/log-work
    ```' 'after a 4-space-indented ``` (indented code, not a fence)'

run_prompt 'do A, then /log-work, then B'
assert_contains "$HOOK_OUT" 'up to /log-work' 'the message scopes the log to the work before /log-work'
assert_contains "$HOOK_OUT" 'second time' 'the message says not to run twice'
assert_contains "$HOOK_OUT" 'only talking about' 'the message skips talk about the command'

section 'It stays silent otherwise'

silent 'tail /var/log/syslog' '/var/log'
silent 'open /login' '/login'
silent 'see /logs' '/logs'
silent 'read a/log-work' 'a/log-work'
silent 'use `/log-work` to log' '/log-work in backticks'
silent 'run /log-work/file' '/log-work/ path'
silent 'open /log-work.txt' '/log-work.txt'
silent 'a ./log-work here' './log-work'
silent '//log-work' '//log-work'
silent 'the /log-work-file' '/log-work-'
silent 'see /log-works' '/log-works'
silent 'log the work' 'no /log-work'
silent '/LOG-WORK' 'upper case (case-sensitive)'
silent 'open a/log-work./foo' '/log-work./ path'
silent 'the /log-work.-x flag' '/log-work.- word'
silent 'set key=/log-work' 'key=/log-work'
silent 'pass --dir=/log-work' '--dir=/log-work'
silent '/log' 'the bare /log (renamed to /log-work)'
silent 'do task A, then /log, then task B' 'a bare /log mid-prompt'
silent 'then /log work' '/log followed by a space and work'
silent 'do task A then task B' 'a prompt without /log-work'
silent '' 'an empty prompt'
silent 'before
```
/log-work
```
after' '/log-work inside a fenced code block'
silent 'before
~~~sh
do A, then /log-work
~~~
after' '/log-work inside a tilde fence'
silent 'text
```
/log-work
and the fence never closes' '/log-work in an unclosed fence'
silent 'text
   ```
/log-work
   ```' '/log-work inside a 3-space-indented fence'
silent 'text
```
~~~
/log-work
```' '/log-work after a ~~~ line inside a ``` fence (a ~~~ does not close it)'
silent 'text
````
```
/log-work
````' '/log-work after a shorter ``` inside a ```` fence'

section 'It fails open'

out="$(printf '' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'no input: exit 0'
assert_empty "$out" 'no input: silent'

out="$(printf 'not json at all /log-work' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'invalid JSON: exit 0'
assert_empty "$out" 'invalid JSON: silent'

out="$(printf '{"hook_event_name":"UserPromptSubmit"}' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'no prompt key: exit 0'
assert_empty "$out" 'no prompt key: silent'

out="$(printf '{"prompt":42}' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'a non-string prompt: exit 0'
assert_empty "$out" 'a non-string prompt: silent'

out="$(printf '{"prompt":null}' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'a null prompt: exit 0'
assert_empty "$out" 'a null prompt: silent'

out="$(printf '[1,2]' | bash "$HOOK" 2>&1)"; rc=$?
assert_eq 0 "$rc" 'a JSON array: exit 0'
assert_empty "$out" 'a JSON array: silent'

section 'It finds a parser, or says it cannot'

# A PATH holding only the named tools, so the hook cannot find the others.
only_path() { # dir, tool...
  local dir="$1" t p; shift
  mkdir -p "$dir"
  for t in "$@"; do
    p="$(command -v "$t" 2>/dev/null)" && tool_link "$p" "$dir/$t"
  done
}

only_path "$TEST_TMP/py-only" awk python3
# Guard against a vacuous pass: the python3 we linked must actually run.
if "$TEST_TMP/py-only/python3" -c 'import sys; sys.exit(sys.version_info[0] < 3)' >/dev/null 2>&1; then
  out="$(prompt_json 'do A, then /log-work' | env PATH="$TEST_TMP/py-only" "$BASH" "$HOOK" 2>/dev/null)"; rc=$?
  assert_eq 0 "$rc" 'python3 only: exit 0'
  assert_contains "$out" 'dev-workbook:log-work' 'python3 only: still detects /log-work'
  out="$(prompt_json 'tail /var/log' | env PATH="$TEST_TMP/py-only" "$BASH" "$HOOK" 2>/dev/null)"
  assert_empty "$out" 'python3 only: still silent on /var/log'
  out="$(prompt_json 'x é/log-work y' | env PATH="$TEST_TMP/py-only" "$BASH" "$HOOK" 2>/dev/null)"
  assert_contains "$out" 'dev-workbook:log-work' 'python3 only: a non-ASCII prompt still parses'
else
  nope 'python3 only: a working python3 to test with' "$(command -v python3 || echo 'none on PATH')"
fi

# A `python` that is Python 2 is not a parser: same one stderr line as none at all.
mkdir -p "$TEST_TMP/py2"
only_path "$TEST_TMP/py2" awk
printf '#!/bin/sh\nexit 1\n' > "$TEST_TMP/py2/python"; chmod +x "$TEST_TMP/py2/python"
out="$(printf '{"prompt":"/log-work"}' | env PATH="$TEST_TMP/py2" "$BASH" "$HOOK" 2>"$TEST_TMP/py2.err")"; rc=$?
assert_eq 0 "$rc" 'only a Python 2 python: exit 0'
assert_empty "$out" 'only a Python 2 python: silent stdout'
assert_contains "$(cat "$TEST_TMP/py2.err")" 'no JSON parser' 'only a Python 2 python: stderr names the missing parser'

# No awk: one stderr line, not silence.
only_path "$TEST_TMP/no-awk" python3
out="$(printf '{"prompt":"/log-work"}' | env PATH="$TEST_TMP/no-awk" "$BASH" "$HOOK" 2>"$TEST_TMP/no-awk.err")"; rc=$?
assert_eq 0 "$rc" 'no awk: exit 0'
assert_empty "$out" 'no awk: silent stdout'
assert_contains "$(cat "$TEST_TMP/no-awk.err")" 'no awk' 'no awk: stderr says so'

# A prompt without /log-work is dismissed before any parser or awk is looked for.
out="$(printf '{"prompt":"do A then B"}' | env PATH="$TEST_TMP/no-parser" "$BASH" "$HOOK" 2>&1)"
assert_empty "$out" 'no /log-work, no parser: nothing on stdout or stderr'

# A large prompt without /log-work returns quickly.
big="$(head -c 3000000 /dev/zero | tr '\0' 'a')"
start=$SECONDS
out="$(printf '{"prompt":"%s"}' "$big" | bash "$HOOK" 2>&1)"
assert_empty "$out" 'a 3 MB prompt without /log-work: silent'
[ $((SECONDS - start)) -le 3 ] && ok 'a 3 MB prompt without /log-work: within 3 s' \
  || nope 'a 3 MB prompt without /log-work: within 3 s' "took $((SECONDS - start)) s"

only_path "$TEST_TMP/no-parser" awk
out="$(printf '{"prompt":"/log-work"}' | env PATH="$TEST_TMP/no-parser" "$BASH" "$HOOK" 2>"$TEST_TMP/no-parser.err")"; rc=$?
assert_eq 0 "$rc" 'no parser on PATH: exit 0'
assert_empty "$out" 'no parser on PATH: silent stdout'
err="$(cat "$TEST_TMP/no-parser.err")"
assert_contains "$err" 'no JSON parser' 'no parser on PATH: stderr names the missing parser'
assert_eq 1 "$(printf '%s\n' "$err" | grep -c .)" 'no parser on PATH: exactly one stderr line'

section 'It is registered and executable'

registered="$(jq -r '.hooks.UserPromptSubmit[].hooks[].command' "$REPO_ROOT/hooks/hooks.json" 2>/dev/null)"
assert_contains "$registered" 'hooks/log-command.sh' 'hooks.json registers it under UserPromptSubmit'

[ -x "$HOOK" ] && ok 'hooks/log-command.sh is executable on disk' \
  || nope 'hooks/log-command.sh is executable on disk' "$(ls -l "$HOOK")"
if git -C "$REPO_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  mode="$(git -C "$REPO_ROOT" ls-files -s hooks/log-command.sh | cut -d' ' -f1)"
  assert_eq 100755 "$mode" 'git tracks hooks/log-command.sh as executable (100755)'
fi

finish
