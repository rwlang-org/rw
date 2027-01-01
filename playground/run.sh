# Runs in the container: compiles the program on stdin and runs it. Prints
# `compile` if that failed or `run`, and then the output of the program.
set -u
ulimit -c 0
cat > main.rw

# At most 64 KiB of each. What follows is read and dropped, so that the program
# does not stop because of it.
limit() { head -c 65536; cat > /dev/null; }

limited() {   # limited SECONDS COMMAND...
  # What bash and timeout themselves say about the end of the program is dropped.
  { { { timeout -s KILL "$1" bash -c 'exec "$@" 2>&3 3>&- 4>&-' - "${@:2}" < /dev/null; echo $? > status
      } 2> /dev/null | limit; } 3>&1 1>&4 | limit >&2; } 4>&1
  return "$(cat status)"
}

errors=$(limited 20 rwc build main.rw -o main 2>&1)
status=$?
if [ $status != 0 ]; then
  echo compile
  printf '%s\n' "$errors" >&2
  [ $status != 137 ] || echo "the compiler took too long or too much memory" >&2
  exit $status
fi
echo run
[ -z "$errors" ] || printf '%s\n' "$errors" >&2   # warnings
limited 10 ./main
