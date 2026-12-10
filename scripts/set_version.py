"""Write a version number into src/version.py and the exe version resource.

    python scripts/set_version.py 1.2.3
"""
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
v = sys.argv[1].lstrip("vV")
nums = [int(n) for n in re.findall(r"\d+", v)[:4]]
nums += [0] * (4 - len(nums))
(root / "src" / "version.py").write_text(
    '# The app version. Change it and push to main to publish a release (the workflow tags it v<version>).\n'
    f'__version__ = "{v}"\n', encoding="utf-8")
vi = root / "installer" / "version_info.txt"
s = vi.read_text(encoding="utf-8")
tup = "(" + ", ".join(map(str, nums)) + ")"
s = re.sub(r"filevers=\([^)]*\)", f"filevers={tup}", s)
s = re.sub(r"prodvers=\([^)]*\)", f"prodvers={tup}", s)
s = re.sub(r"'FileVersion', '[^']*'", f"'FileVersion', '{v}'", s)
s = re.sub(r"'ProductVersion', '[^']*'", f"'ProductVersion', '{v}'", s)
vi.write_text(s, encoding="utf-8")
print(f"version set to {v}")
