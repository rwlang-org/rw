"use strict";

const EXAMPLES = {
  "Hello": `def main() -> int:
    print("Hello from rw!")
    return 0
`,
  "Fibers": `def square(n: int) -> int:
    sleep(100)
    return n * n

def main() -> int:
    # All of them sleep at the same time.
    started = mono_ns()
    fs = [spawn square(n) for n in range(10)]
    print([await f for f in fs])
    print(f"{(mono_ns() - started) / 1000000} ms")
    return 0
`,
  "Channels": `def produce(ch: Channel[int], n: int) -> void:
    for i in range(n):
        chan_send(ch, i * i)
    chan_close(ch)

def main() -> int:
    ch: Channel[int] = chan_new(0)
    spawn produce(ch, 5)
    for v in ch:
        print(v)
    return 0
`,
  "Enums and match": `enum Shape:
    Circle(float)
    Rect(float, float)

def area(s: Shape) -> float:
    match s:
        case Shape.Circle(r):
            return 3.14159 * r * r
        case Shape.Rect(w, h):
            return w * h

def main() -> int:
    for s in [Shape.Circle(1.0), Shape.Rect(2.0, 3.0)]:
        print(f"{s}: {area(s)}")
    return 0
`,
};

const $ = (id) => document.getElementById(id);
const code = $("code");

function show(status, stdout = "", stderr = "") {
  $("status").textContent = status;
  $("stdout").textContent = stdout;
  $("stderr").textContent = stderr;
}

async function call(path, body) {
  const options = body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const answer = await fetch(path, options);
  const result = await answer.json();
  if (!answer.ok) throw new Error(result.error);
  return result;
}

/* Runs an action while its button cannot be pressed again. */
async function busy(button, status, action) {
  if (button.disabled) return;
  button.disabled = true;
  show(status);
  try {
    await action();
  } catch (e) {
    show(`Failed: ${e.message}`);
  } finally {
    button.disabled = false;
  }
}

const run = () => busy($("run"), "Running…", async () => {
  const r = await call("/api/run", { code: code.value });
  const end = r.stage === "compile" ? "It does not compile."
    : r.timeout ? "Stopped: the program took too long or too much memory."
    : `Exit status ${r.status}`;
  show(end, r.stdout, r.stderr);
});

const share = () => busy($("share"), "Saving…", async () => {
  const { id } = await call("/api/programs", { code: code.value });
  history.pushState(null, "", `/p/${id}`);
  const copied = await navigator.clipboard?.writeText(location.href).then(() => true, () => false);
  show(copied ? "The link is in the clipboard:" : "Link to this program:", location.href);
});

async function load() {
  const id = location.pathname.match(/^\/p\/(\w+)$/)?.[1];
  if (!id) {
    code.value = EXAMPLES[$("examples").value];
    return;
  }
  try {
    code.value = (await call(`/api/programs/${id}`)).code;
  } catch (e) {
    show(`Failed: ${e.message}`);
  }
}

for (const name of Object.keys(EXAMPLES)) $("examples").add(new Option(name));
$("examples").addEventListener("change", () => {
  history.pushState(null, "", "/");
  load();
});
$("run").addEventListener("click", run);
$("share").addEventListener("click", share);
window.addEventListener("popstate", load);
code.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    run();
  } else if (e.key === "Tab" && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
    /* After Escape, Tab leaves the editor as usual. */
    if (code.dataset.leave) return;
    e.preventDefault();
    code.setRangeText("    ", code.selectionStart, code.selectionEnd, "end");
  }
  if (e.key === "Escape") code.dataset.leave = "1";
  else if (e.key !== "Tab") delete code.dataset.leave;
});
load();
