"""Generate the dark theme from the light stylesheets.

    python3 tools/make_dark_css.py

For every rule in web/styles.css and web/login.css that sets a colour, this
writes the same rule, scoped to html[data-theme="dark"], with the colour
moved into the dark range:

- text colours are lightened (white text on coloured buttons is kept);
- light backgrounds become dark surfaces (cards lighter than the page);
- light borders become subtle dark borders;
- mid and strong accent colours (buttons, progress bars, status colours)
  are kept, so green still means good and red still means a problem.

The sidebar is already dark in both themes, so its rules are left alone.
Run this after changing a colour in either stylesheet; a test fails if the
generated files are out of date.
"""
import colorsys
import re
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
PAIRS = (("styles.css", "dark.css"), ("login.css", "login-dark.css"))
DARK = 'html[data-theme="dark"]'
HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGBA = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(,\s*[\d.]+\s*)?\)")
SKIP_SELECTOR = re.compile(r"sidebar|\.nav-|\.brand|side-nav")
BRAND_TEXT_VARS = ("green", "green-dark")  # brand colours also used as text
VAR = re.compile(r"var\(--([a-z-]+)\)")
TEXT_PROPS = {"color", "caret-color", "accent-color", "fill", "outline-color", "text-decoration-color"}
BACKGROUND_PROPS = {"background", "background-color", "background-image"}


def parse_hex(text):
    text = text.lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))


def to_hex(rgb):
    return "#" + "".join(f"{round(max(0, min(1, c)) * 255):02x}" for c in rgb)


def shift(color, role):
    r, g, b = parse_hex(color)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    light = l * 100
    if role == "text":
        if light >= 85:          # white text on a coloured button or badge
            return color
        light = min(92, 100 - light * 0.82)
        s *= 0.9
    elif role == "background":
        if light >= 80:          # cards, page, tinted panels
            light = max(5, 15 - (100 - light) * 0.9)
            s *= 0.3
        elif light >= 60:        # soft fills
            light = 26
            s *= 0.6
        else:                    # accents: buttons, bars, dots
            return color
    else:  # border
        if light >= 70:
            light = 20 + (100 - light) * 0.6
            s *= 0.5
        else:
            return color
    return to_hex(colorsys.hls_to_rgb(h, light / 100, s))


def shift_rgba(match, role):
    rgb = tuple(int(match.group(i)) for i in (1, 2, 3))
    shifted = shift("#" + "".join(f"{c:02x}" for c in rgb), role)
    r, g, b = (int(shifted[i:i + 2], 16) for i in (1, 3, 5))
    alpha = match.group(4) or ""
    return f"rgba({r}, {g}, {b}{alpha.replace(' ', '')})" if alpha else f"rgb({r}, {g}, {b})"


def has_colour(value):
    return bool(HEX.search(value) or RGBA.search(value))


def role_for(prop):
    if prop.startswith("--"):
        name = prop[2:]
        if name in ("ink", "muted"):
            return "text"
        if name == "line":
            return "border"
        if name in ("paper", "green-soft"):
            return "background"
        return None              # brand and sidebar colours stay
    if prop in TEXT_PROPS:
        return "text"
    if prop in BACKGROUND_PROPS:
        return "background"
    if prop.startswith("border") or prop in ("outline", "box-shadow"):
        return "border"
    return None


def scope(selector):
    selector = selector.strip()
    if selector.startswith(":root"):
        return DARK + selector[len(":root"):]
    if selector.startswith("html"):
        return DARK + selector[len("html"):]
    return f"{DARK} {selector}"


def root_variables(css):
    match = re.search(r":root\s*\{([^}]*)\}", css)
    found = {}
    for name, value in re.findall(r"--([a-z-]+)\s*:\s*([^;]+)", match.group(1) if match else ""):
        found[name] = value.strip()
    return found


def dark_declarations(body, variables):
    out = []
    for declaration in body.split(";"):
        if ":" not in declaration:
            continue
        prop, value = (part.strip() for part in declaration.split(":", 1))
        prop = prop.lower()
        if prop == "color-scheme":
            out.append("color-scheme: dark")
            continue
        role = role_for(prop)
        if role == "text" and not has_colour(value):
            # var(--green) as text: swap in a lighter green that reads on dark.
            names = [name for name in VAR.findall(value) if name in BRAND_TEXT_VARS and name in variables]
            if names:
                value = VAR.sub(lambda m: variables.get(m.group(1), m.group(0))
                                if m.group(1) in BRAND_TEXT_VARS else m.group(0), value)
        if role is None or not has_colour(value):
            continue
        value = HEX.sub(lambda m: shift(m.group(0), role), value)
        value = RGBA.sub(lambda m: shift_rgba(m, role), value)
        out.append(f"{prop}: {value}")
    return out


def convert(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    variables = root_variables(css)
    output = []

    def rules(text, indent=""):
        for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
            selectors = [s for s in match.group(1).split(",") if s.strip()]
            if any(SKIP_SELECTOR.search(s) for s in selectors):
                continue
            declarations = dark_declarations(match.group(2), variables)
            if declarations:
                output.append(f"{indent}{', '.join(scope(s) for s in selectors)} {{ {'; '.join(declarations)}; }}")

    position = 0
    for media in re.finditer(r"@media[^{]+\{((?:[^{}]*\{[^{}]*\})*)\s*\}", css):
        rules(css[position:media.start()])
        before = len(output)
        rules(media.group(1), "  ")
        if len(output) > before:
            output.insert(before, media.group(0).split("{", 1)[0].strip() + " {")
            output.append("}")
        position = media.end()
    rules(css[position:])
    return output


def build(source):
    lines = convert(source)
    return ("/* Generated by tools/make_dark_css.py from the light stylesheet. Don't edit by hand. */\n"
            + "\n".join(lines) + "\n")


def main():
    stale = []
    for light, dark in PAIRS:
        text = build((WEB / light).read_text())
        if "--check" in sys.argv:
            if (WEB / dark).read_text() != text:
                stale.append(dark)
        else:
            (WEB / dark).write_text(text)
            print(f"wrote web/{dark}")
    if stale:
        print("Out of date: " + ", ".join(stale) + ". Run python3 tools/make_dark_css.py")
        sys.exit(1)


if __name__ == "__main__":
    main()
