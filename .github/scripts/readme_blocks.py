"""Write the README's "Setup and run" step 2 and step 3 code blocks to files, so CI runs them exactly as written.

step2.sh (bash block), step2.ps1 (PowerShell block), step3.txt (the shared block, one command per line).
"""
import pathlib
import re
import sys

readme = (pathlib.Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")


def section(start: str, end: str) -> str:
    i = readme.index(start)
    return readme[i:readme.index(end, i)]


def blocks(text: str, lang: str) -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)```", text, re.S)


step2 = section("**2. Open one gate", "**3. ")
bash2 = blocks(step2, "bash")[-1]  # the first bash block starts the server; the last one is the client
ps2 = blocks(step2, "powershell")[0]
step3 = section("**3. ", "**4. ")
cmds3 = [line.split("#")[0].strip() for line in blocks(step3, "bash")[0].splitlines()]
cmds3 = [c for c in cmds3 if c]
assert "curl" in bash2 and "Invoke-RestMethod" in ps2 and cmds3, "README step 2 or 3 changed shape"
(out / "step2.sh").write_text(bash2, encoding="utf-8")
(out / "step2.ps1").write_text(ps2, encoding="utf-8")
(out / "step3.txt").write_text("\n".join(cmds3) + "\n", encoding="utf-8")
print(f"step2.sh {len(bash2.splitlines())} lines, step2.ps1 {len(ps2.splitlines())} lines, step3 {len(cmds3)} commands")
