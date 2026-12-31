# Command-line program

Program: [`word_count.rw`](../../examples/cookbook/word_count.rw)

A small `wc`: it counts words, or lines with `-l`, in files or in standard input.

Turn the arguments into a value of your own type first. What is wrong with them is
an `Err`, and the rest of the program never looks at the arguments again:

```rw
class Options:
    lines: bool
    files: List[string]

def parse_args(args: List[string]) -> Result[Options, string]:
    lines = false
    files: List[string] = []
    for a in args:
        if a == "-l":
            lines = true
        elif a != "-" and str_starts_with(a, "-"):
            return Err(f"unknown option {a}")
        else:
            files = list_push(files, a)
    return Ok(Options(lines, files if len(files) > 0 else ["-"]))
```

Reading a file can fail, which `Option` shows. `-` stands for standard input:

```rw
def read_input(file: string) -> Option[string]:
    if file == "-":
        return Some(process.read_all(0))
    return fs.read_file(file)
```

`main` returns the exit status. By convention, 2 is for wrong arguments and 1 for a
failure. It goes on after a file it cannot read:

```rw
# Errors go to standard error (2), so they do not mix with the result.
def warn(message: string) -> void:
    write_all(2, bytes_from_str(message + "\n"))

def main() -> int:
    match parse_args(os_args()[1:]):
        case Err(message):
            warn(f"word_count: {message}")
            warn("usage: word_count [-l] [FILE...]")
            return 2
        case Ok(options):
            status = 0
            for file in options.files:
                match read_input(file):
                    case Some(text):
                        print(f"{count(text, options.lines):>7} {file}")
                    case None:
                        warn(f"word_count: cannot read {file}")
                        status = 1
            return status
```

Build it, because `rwc run` passes no arguments:

```sh
rwc build word_count.rw
./word_count -l README.md
echo 'two words' | ./word_count
```
