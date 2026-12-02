import json
import os
import re
import signal
import sys

signal.signal(signal.SIGPIPE, signal.SIG_DFL)
PHP = os.environ.get("PHPBOX_PHP", "").split()


def minor(v):
    """Return (major, minor) tuple of a PHP version string."""
    m = re.match(r"(\d+)\.(\d+)", v)
    return (int(m[1]), int(m[2])) if m else (0, 0)


def vkey(v):
    """Sortable key for versions like 8.2.1, v6.7.15.1, 1.7.8.10 or 2.4.8-p3."""
    m = re.match(r"v?(\d+(?:\.\d+)*)(?:-p(\d+))?", v)
    if not m:
        return (0,) * 5
    nums = [int(x) for x in m[1].split(".")][:4]
    return tuple(nums + [0] * (4 - len(nums)) + [int(m[2] or 0)])


def stable(v):
    """True for releases without alpha/beta/rc/dev markers."""
    return not re.search(r"alpha|beta|rc|dev|trunk", v, re.I)


def matches(v, q):
    """True if version v satisfies query q (exact, prefix or latest)."""
    return q == "latest" or v.startswith(q + ".") or v.startswith(q + "-p")


def php_range(lo, hi):
    """Image PHP versions between lo and hi inclusive."""
    return [p for p in PHP if minor(lo) <= minor(p) <= minor(hi)]


def php_term(term):
    """Image PHP versions satisfying one constraint term like ~8.2.0, ^8.1, >=7.4, <8.4 or *, None when unparsable."""
    if term in ("*", ""):
        return set(PHP)
    m = re.match(r"(~|\^|>=|<=|>|<|==|=)?v?(\d+)\.(\d+)(?:\.(\d+))?", term)
    if not m:
        return None
    op, lo, patch = m[1] or "", (int(m[2]), int(m[3])), int(m[4] or 0)
    if op in ("", "=", "==") or op == "~" and m[4] is not None:
        test = lambda pk: pk == lo
    elif op in (">=", ">"):
        test = lambda pk: pk >= lo
    elif op == "<=":
        test = lambda pk: pk <= lo
    elif op == "<":
        test = lambda pk: pk < lo or pk == lo and patch > 0
    else:
        test = lambda pk: pk >= lo and pk[0] == lo[0]
    return {p for p in PHP if test(minor(p))}


def php_constraint(c):
    """Image PHP versions satisfying a composer constraint like ~8.2.0||~8.3.0 or >=8.1 <8.4."""
    out = set()
    for part in re.split(r"\|\|?", c or ""):
        allowed = None
        for term in re.split(r"[\s,]+", part.strip()):
            versions = php_term(term)
            if versions is not None:
                allowed = versions if allowed is None else allowed & versions
        out |= allowed or set()
    return sorted(out, key=minor)


def php_locked(lock, php):
    """Narrow image PHP versions to those every package of a composer.lock allows; unsatisfiable constraints are ignored."""
    for pkg in lock.get("packages", []):
        c = pkg.get("require", {}).get("php")
        allowed = php_constraint(c) if c else None
        if allowed and set(php) & set(allowed):
            php = [x for x in php if x in allowed]
    return php


def expand(entries):
    """Expand composer/2.0 minified package metadata."""
    out, cur = [], {}
    for e in entries:
        cur = dict(cur)
        for k, v in e.items():
            if v == "__unset":
                cur.pop(k, None)
            else:
                cur[k] = v
        out.append(cur)
    return out


def rows_prestashop(data):
    """Rows (version, php list from 8.0, base, url) from api.prestashop-project.org."""
    for e in data:
        lo = max(e["php_min_version"], "8.0", key=minor)
        yield e["version"], php_range(lo, e["php_max_version"]), e["version"], e["zip_download_url"]


def rows_composer(data, package):
    """Rows (version, php list, base, url) from a composer p2 package file."""
    entries = data["packages"][package]
    if data.get("minified"):
        entries = expand(entries)
    for e in entries:
        base = e.get("extra", {}).get("magento_version") or e["version"]
        yield e["version"], php_constraint(e.get("require", {}).get("php")), base, ""


def rows_woocommerce(data):
    """Rows (version, php list, base, url) from the wordpress.org plugin API."""
    php = [p for p in PHP if minor(p) >= minor(data.get("requires_php") or "7.4")]
    for v, url in data["versions"].items():
        yield v, php, v, url


def lock_magento(lock, platform_php):
    """Print version, php and Magento base version detected from a composer.lock."""
    pkgs = {p["name"]: p for p in lock.get("packages", [])}
    for name in ("magento/product-community-edition", "magento/product-enterprise-edition",
                 "mage-os/product-community-edition", "mage-os/product-minimal-edition"):
        if name in pkgs:
            p = pkgs[name]
            base = p.get("extra", {}).get("magento_version") or p["version"]
            break
    else:
        p = pkgs.get("magento/framework")
        if not p:
            sys.exit(1)
        m = re.match(r"103\.0\.(\d+)(-p\d+)?", p["version"])
        if not m:
            sys.exit(1)
        base = f"2.4.{m[1]}{m[2] or ''}"
    php = php_locked(lock, php_constraint(p.get("require", {}).get("php")))
    if platform_php and minor(platform_php) in [minor(x) for x in PHP]:
        php = [x for x in PHP if minor(x) == minor(platform_php)]
    if not php:
        sys.exit(2)
    print(p["version"].lstrip("v"), php[-1], base.lstrip("v"), "-")


def project_php(composer):
    """Print the newest image PHP allowed by config.platform.php or require.php of a composer.json."""
    platform_php = composer.get("config", {}).get("platform", {}).get("php", "")
    if platform_php:
        php = [x for x in PHP if minor(x) == minor(platform_php)]
    else:
        php = php_constraint(composer.get("require", {}).get("php")) if composer.get("require", {}).get("php") else PHP
    if not php:
        sys.exit(2)
    print(php[-1])


def main():
    source, mode, *rest = sys.argv[1:]
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(1)
    if source == "lock":
        lock_magento(data, rest[0] if rest else "")
        return
    if source == "project":
        project_php(data)
        return
    if source == "prestashop":
        rows = rows_prestashop(data)
    elif source == "composer":
        rows = rows_composer(data, rest.pop(0))
    else:
        rows = rows_woocommerce(data)
    rows = [r for r in rows if r[1]]
    query = rest[0] if rest else ""

    if mode == "list":
        seen = set()
        for v, php, base, _ in sorted(rows, key=lambda r: vkey(r[0]), reverse=True):
            if stable(v) and v not in seen:
                seen.add(v)
                extra = f"  (Magento {base})" if base != v else ""
                print(f"{v:<14} PHP {php[0]}-{php[-1]}{extra}")
        return

    hits = [r for r in rows if r[0] == query] or [r for r in rows if stable(r[0]) and matches(r[0], query)]
    if not hits:
        sys.exit(1)
    v, php, base, url = max(hits, key=lambda r: vkey(r[0]))
    print(v, php[-1], base, url or "-")


main()
