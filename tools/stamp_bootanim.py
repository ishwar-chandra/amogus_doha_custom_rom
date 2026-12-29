#!/usr/bin/env python3
import hashlib, io, math, os, re, shutil, sys, tarfile, zipfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

src_root = Path(sys.argv[1])
line1 = sys.argv[2]
line2 = sys.argv[3]
canvas_w = int(sys.argv[4]) if len(sys.argv) > 4 else 1080
canvas_h = int(sys.argv[5]) if len(sys.argv) > 5 else 2280
logo_scale = float(sys.argv[6]) if len(sys.argv) > 6 else 0.80
bundled_font = sys.argv[7] if len(sys.argv) > 7 else ""

FONT_SCRIPT_CANDS = [
    bundled_font,
    "/usr/share/fonts/truetype/playwrite/PlaywriteID.ttf",
    "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/truetype/inter/Inter-SemiBold.ttf",
    "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Medium.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_REG_CANDS = [
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/opentype/inter/InterDisplay-Regular.otf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]

def tracked_width(draw, text, font, tracking):
    if not text:
        return 0.0
    return sum(draw.textlength(ch, font=font) for ch in text) + tracking * (len(text) - 1)

def draw_tracked(draw, x, y, text, font, fill, tracking):
    cx = x
    for ch in text:
        draw.text((cx, y), ch, font=font, fill=fill)
        cx += draw.textlength(ch, font=font) + tracking

def load_font(cands, size):
    for c in cands:
        if c and os.path.isfile(c):
            try:
                f = ImageFont.truetype(c, size)
                try:
                    axes = f.get_variation_axes()
                    if any(a.get("name") == b"Weight" for a in axes):
                        f.set_variation_by_axes([400])
                except Exception:
                    pass
                return f, c
            except Exception:
                pass
    return ImageFont.load_default(), "default"

def rewrite_desc_txt(raw: bytes, tw: int, th: int) -> bytes:
    if tw <= 0 or th <= 0:
        return raw
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    lines = text.splitlines(keepends=True)
    for idx, ln in enumerate(lines):
        stripped = ln.rstrip("\r\n")
        m = re.match(r"^(\s*)(\d+)(\s+)(\d+)(\s+)(\d+)(\s*)$", stripped)
        if m:
            eol = ln[len(stripped):] or "\n"
            lines[idx] = f"{m.group(1)}{tw}{m.group(3)}{th}{m.group(5)}{m.group(6)}{m.group(7)}{eol}"
            break
    # Allow bootanimation outro (part2) to exit immediately once Android finishes booting
    # instead of blocking for 60 extra frames (~2s) after boot_progress_enable_screen.
    out = re.sub(r"(?m)^(\s*)c(\s+1\s+\d+\s+part2\b)", r"\1p\2", "".join(lines))
    return out.encode("utf-8")

def patch_sibling_bootanim_files(folder: Path, tw: int, th: int) -> None:
    if tw <= 0 or th <= 0:
        return
    desc = folder / "desc.txt"
    if desc.is_file():
        orig = desc.with_name(desc.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(desc, orig)
        new_desc = rewrite_desc_txt(orig.read_bytes(), tw, th)
        if desc.read_bytes() != new_desc:
            desc.write_bytes(new_desc)
    mk = folder / "Android.mk"
    if mk.is_file():
        orig = mk.with_name(mk.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(mk, orig)
        mk_txt = orig.read_text(encoding="utf-8", errors="ignore")
        new_mk = re.sub(
            r"(?m)^(\s*IMAGEHEIGHT\s*:?=\s*)\$\((?:IMAGEWIDTH|IMAGESIZE)\)\s*$",
            rf"\1$(if $(TARGET_SCREEN_HEIGHT),$(TARGET_SCREEN_HEIGHT),{th})",
            mk_txt,
        )
        new_mk = re.sub(
            r"(?m)^(\s*IMAGEWIDTH\s*:?=\s*)\$\(IMAGESIZE\)\s*$",
            rf"\1$(if $(TARGET_SCREEN_WIDTH),$(TARGET_SCREEN_WIDTH),{tw})",
            new_mk,
        )
        if new_mk != mk_txt and mk.read_text(encoding="utf-8", errors="ignore") != new_mk:
            mk.write_text(new_mk, encoding="utf-8")
    # crDroid 17.0+ builds bootanimation.zip via Android.bp + gen-bootanimation.sh,
    # which hardcodes square desc_w=680/desc_h=680 and would vertically squash our
    # full-screen (tw x th) frames unless the desc.txt header matches tw x th.
    gen_sh = folder / "gen-bootanimation.sh"
    if gen_sh.is_file():
        orig = gen_sh.with_name(gen_sh.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(gen_sh, orig)
        sh_txt = orig.read_text(encoding="utf-8", errors="ignore")
        new_sh = re.sub(
            r'(?m)^(\s*echo\s+")\$\{desc_w\}\s+\$\{desc_h\}(\s+\$\{FPS\}"\s*>\s*"\$\{INTERMEDIATES\}/desc\.txt"\s*)$',
            rf'\g<1>{tw} {th}\g<2>',
            sh_txt,
        )
        if new_sh != sh_txt and gen_sh.read_text(encoding="utf-8", errors="ignore") != new_sh:
            gen_sh.write_text(new_sh, encoding="utf-8")

def nonblack_bbox(im: Image.Image):
    gray = im.convert("L").point(lambda p: 255 if p > 12 else 0)
    return gray.getbbox()

def merge_bbox(acc, box):
    if not box:
        return acc
    if not acc:
        return box
    return (min(acc[0], box[0]), min(acc[1], box[1]), max(acc[2], box[2]), max(acc[3], box[3]))

def ease_in_out_sine(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return -(math.cos(math.pi * u) - 1.0) / 2.0

def ease_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3

def make_slanted_reveal_mask(w: int, h: int, x_edge: float, feather: float = 18.0, slant: float = 0.20) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    mp = m.load()
    y_mid = h * 0.5
    x_min = max(0, int(x_edge - feather - abs(slant) * h))
    x_max = min(w, int(x_edge + feather + abs(slant) * h) + 2)
    if x_min > 0:
        ImageDraw.Draw(m).rectangle([0, 0, x_min, h], fill=255)
    for y in range(h):
        local_edge = x_edge + (y_mid - y) * slant
        for x in range(x_min, x_max):
            diff = local_edge - x
            if diff >= feather:
                mp[x, y] = 255
            elif diff > -feather:
                mp[x, y] = int(round(255.0 * (diff + feather) / (2.0 * feather)))
    return m

L1_GRAD_STOPS = [
    (0.00, (255, 118, 118)),
    (0.22, (255, 196, 102)),
    (0.46, (124, 240, 178)),
    (0.72, (104, 214, 255)),
    (1.00, (192, 152, 255)),
]
L2_GRAD_STOPS = [
    (0.00, (125, 211, 252)),
    (0.50, (165, 200, 255)),
    (1.00, (196, 174, 255)),
]

def sample_gradient(stops, t: float):
    t = max(0.0, min(1.0, t))
    if t <= stops[0][0]:
        return stops[0][1]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            u = (t - t0) / max(1e-6, (t1 - t0))
            return tuple(int(round(c0[k] + (c1[k] - c0[k]) * u)) for k in range(3))
    return stops[-1][1]

def make_gradient_text(alpha_mask: Image.Image, stops, glow_alpha: int = 75):
    w, h = alpha_mask.size
    box = alpha_mask.getbbox()
    if not box:
        return Image.new("RGBA", (w, h), (0, 0, 0, 0)), (0, 0, w, h)
    x0, _, x1, _ = box
    span = max(1, x1 - x0)
    grad = Image.new("RGB", (w, h), (0, 0, 0))
    px = grad.load()
    for x in range(max(0, x0 - 20), min(w, x1 + 20)):
        c = sample_gradient(stops, (x - x0) / float(span))
        for y in range(h):
            px[x, y] = c
    colored = grad.convert("RGBA")
    colored.putalpha(alpha_mask)

    glow_a = alpha_mask.filter(ImageFilter.GaussianBlur(radius=5.0)).point(lambda p: int(p * glow_alpha / 255.0))
    glow = grad.convert("RGBA")
    glow.putalpha(glow_a)

    sh_a = alpha_mask.point(lambda p: int(p * 175 / 255))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh_fill = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    sh_fill.putalpha(sh_a)
    shadow.paste(sh_fill, (0, 2))

    out = Image.alpha_composite(shadow, glow)
    out = Image.alpha_composite(out, colored)
    return out, box

class FooterAnimator:
    """Pre-renders colorful crDroid-spectrum Playwrite Indonesia line1 + cyan-lavender
    Inter Regular line2 and generates per-frame sequential handwriting reveal strips."""
    def __init__(self, w: int, h: int):
        self.w = w
        self.h = h
        self.strip_h = max(220, int(round(h * 0.125)))
        self.strip_y0 = h - self.strip_h

        s1 = max(18, int(round(w * 0.031)))
        s2 = max(14, int(round(w * 0.024)))
        f1, self.font1_path = load_font(FONT_SCRIPT_CANDS, s1)
        f2, self.font2_path = load_font(FONT_REG_CANDS, s2)
        t2 = max(0.8, w * 0.0016)

        m1 = Image.new("L", (w, self.strip_h), 0)
        d1 = ImageDraw.Draw(m1)
        b1 = d1.textbbox((0, 0), line1, font=f1)
        w1 = b1[2] - b1[0]
        h1 = b1[3] - b1[1]

        m2 = Image.new("L", (w, self.strip_h), 0)
        d2 = ImageDraw.Draw(m2)
        w2 = tracked_width(d2, line2, f2, t2)

        bottom_pad = max(28, int(round(h * 0.048)))
        gap = max(14, int(round(s1 * 0.52)))
        y2 = self.strip_h - bottom_pad - s2
        y1 = y2 - gap - h1 - b1[1]
        x1 = (w - w1) / 2.0 - b1[0]
        x2 = (w - w2) / 2.0

        # Render full string at once so HarfBuzz keeps Playwrite cursive connections intact
        d1.text((x1, y1), line1, font=f1, fill=255)
        draw_tracked(d2, x2, y2, line2, f2, 240, t2)

        self.l1_layer, self.l1_box = make_gradient_text(m1, L1_GRAD_STOPS, glow_alpha=75)
        self.l2_layer, self.l2_box = make_gradient_text(m2, L2_GRAD_STOPS, glow_alpha=45)
        self.steady = Image.alpha_composite(self.l1_layer, self.l2_layer)

        # Precompute vertical stroke centroid per x column for the color-matched pen-tip glint
        self.col_y = {}
        px_a = m1.load()
        last_y = (self.l1_box[1] + self.l1_box[3]) / 2.0
        for x in range(self.l1_box[0], self.l1_box[2]):
            ys = [y for y in range(self.l1_box[1], self.l1_box[3]) if px_a[x, y] > 40]
            if ys:
                last_y = sum(ys) / len(ys)
            self.col_y[x] = last_y

    def render_overlay(self, intro_idx, intro_total):
        # None means loop/post-intro part -> full steady footer
        if intro_idx is None or intro_total <= 1:
            return self.steady

        # Finish line1 writing over ~72% of part0 (capped at 36 frames), line2 follows cleanly
        l1_start = 1
        l1_dur = max(8, min(36, int(round(intro_total * 0.72))))
        l2_start = max(l1_start + 4, int(round(l1_start + l1_dur * 0.78)))
        l2_dur = max(6, min(18, intro_total - l2_start))

        p1 = ease_in_out_sine((intro_idx - l1_start) / float(l1_dur))
        p2 = ease_out_cubic((intro_idx - l2_start) / float(l2_dur))
        if p1 >= 0.999 and p2 >= 0.999:
            return self.steady

        strip = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
        if p1 > 0.0:
            if p1 >= 0.999:
                strip = Image.alpha_composite(strip, self.l1_layer)
            else:
                x0, x1 = self.l1_box[0] - 8, self.l1_box[2] + 12
                x_edge = x0 + (x1 - x0) * p1
                m1 = make_slanted_reveal_mask(self.w, self.strip_h, x_edge, feather=18.0, slant=0.20)
                masked1 = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                masked1.paste(self.l1_layer, (0, 0), m1)
                strip = Image.alpha_composite(strip, masked1)

                cx = max(self.l1_box[0], min(self.l1_box[2] - 1, int(round(x_edge))))
                cy = self.col_y[cx]
                spark = math.sin(p1 * math.pi) ** 0.5
                gc = sample_gradient(L1_GRAD_STOPS, (cx - self.l1_box[0]) / max(1.0, float(self.l1_box[2] - self.l1_box[0])))
                glint = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                gd = ImageDraw.Draw(glint)
                gd.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], fill=(gc[0], gc[1], gc[2], int(145 * spark)))
                gd.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(255, 255, 255, int(230 * spark)))
                glint = glint.filter(ImageFilter.GaussianBlur(radius=4.5))
                strip = Image.alpha_composite(strip, glint)

        if p2 > 0.0:
            if p2 >= 0.999:
                strip = Image.alpha_composite(strip, self.l2_layer)
            else:
                x0, x1 = self.l2_box[0] - 6, self.l2_box[2] + 10
                x_edge2 = x0 + (x1 - x0) * p2
                m2 = make_slanted_reveal_mask(self.w, self.strip_h, x_edge2, feather=20.0, slant=0.10)
                masked2 = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                masked2.paste(self.l2_layer, (0, 0), m2)
                strip = Image.alpha_composite(strip, masked2)

        return strip

def build_intro_index(img_names):
    parts = {}
    for name in img_names:
        norm = name.lstrip("./")
        part = norm.split("/", 1)[0] if "/" in norm else ""
        parts.setdefault(part, []).append(name)
    if not parts:
        return {}, 0
    intro_part = "part0" if "part0" in parts else sorted(parts.keys())[0]
    intro_frames = sorted(parts[intro_part])
    return {n: i for i, n in enumerate(intro_frames)}, len(intro_frames)

def stamp_image_bytes(data: bytes, name: str, union_bbox, anim_cache: dict, intro_idx, intro_total) -> bytes:
    im = Image.open(io.BytesIO(data))
    orig_fmt = im.format or ("PNG" if name.lower().endswith(".png") else "JPEG")
    orig_mode = im.mode
    w, h = im.size
    if w < 180 or h < 180:
        return data

    if canvas_w > 0 and canvas_h > 0:
        tw, th = max(w, canvas_w), max(h, canvas_h)
        rgba = im.convert("RGBA")
        if logo_scale > 0 and abs(logo_scale - 1.0) > 1e-3:
            nw = max(1, int(round(w * logo_scale)))
            nh = max(1, int(round(h * logo_scale)))
            rgba = rgba.resize((nw, nh), Image.LANCZOS)
            sx, sy = nw / float(w), nh / float(h)
        else:
            nw, nh = w, h
            sx, sy = 1.0, 1.0
        if union_bbox:
            vcx = ((union_bbox[0] + union_bbox[2]) / 2.0) * sx
            vcy = ((union_bbox[1] + union_bbox[3]) / 2.0) * sy
            ox = int(round(tw / 2.0 - vcx))
            oy = int(round(th / 2.0 - vcy))
        else:
            ox = (tw - nw) // 2
            oy = (th - nh) // 2
        work = Image.new("RGBA", (tw, th), (0, 0, 0, 255))
        work.paste(rgba, (ox, oy))
        w, h = tw, th
    else:
        work = im.convert("RGBA")

    key = (w, h)
    if key not in anim_cache:
        anim_cache[key] = FooterAnimator(w, h)
    fa = anim_cache[key]
    strip_ov = fa.render_overlay(intro_idx, intro_total)
    work.alpha_composite(strip_ov, (0, fa.strip_y0))

    out_im = work
    if orig_fmt.upper() in ("JPEG", "JPG") or orig_mode in ("RGB", "P", "L"):
        out_im = out_im.convert("RGB")
    elif orig_mode != "RGBA":
        out_im = out_im.convert(orig_mode)
    buf = io.BytesIO()
    if orig_fmt.upper() in ("JPEG", "JPG"):
        out_im.save(buf, format="JPEG", quality=92)
    else:
        out_im.save(buf, format="PNG")
    return buf.getvalue()

BOOTANIM_STAMP_VER = "v2"

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def bootanim_input_hash(orig: Path) -> str:
    h = hashlib.sha256()
    h.update(BOOTANIM_STAMP_VER.encode("utf-8"))
    h.update(b"\0")
    h.update(sha256_file(orig).encode("utf-8"))
    for item in (line1, line2, str(canvas_w), str(canvas_h), f"{logo_scale:.6f}", bundled_font):
        h.update(b"\0")
        h.update(item.encode("utf-8"))
    if bundled_font and os.path.isfile(bundled_font):
        h.update(b"\0")
        h.update(sha256_file(Path(bundled_font)).encode("utf-8"))
    return h.hexdigest()[:24]

def process_zip(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    stamp = path.with_name(path.name + ".doha-stamp")
    if not orig.is_file():
        shutil.copy2(path, orig)
    in_hash = bootanim_input_hash(orig)
    if stamp.is_file() and path.is_file():
        expected = f"{in_hash}:{sha256_file(path)[:24]}"
        if stamp.read_text(encoding="utf-8", errors="ignore").strip() == expected:
            patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
            return -1
    tmp = path.with_name(path.name + ".tmp")
    union_bbox = None
    img_names = []
    with zipfile.ZipFile(orig, "r") as zin:
        for info in zin.infolist():
            if not info.is_dir() and info.filename.lower().endswith((".png", ".jpg", ".jpeg")):
                img_names.append(info.filename)
                im = Image.open(io.BytesIO(zin.read(info.filename)))
                if im.width >= 180 and im.height >= 180:
                    union_bbox = merge_bbox(union_bbox, nonblack_bbox(im))
    intro_map, intro_total = build_intro_index(img_names)
    anim_cache = {}
    count = 0
    with zipfile.ZipFile(orig, "r") as zin, zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            low_name = info.filename.lower()
            if not info.is_dir() and low_name.endswith((".png", ".jpg", ".jpeg")):
                raw = stamp_image_bytes(raw, info.filename, union_bbox, anim_cache, intro_map.get(info.filename), intro_total)
                count += 1
            elif not info.is_dir() and os.path.basename(low_name) == "desc.txt":
                raw = rewrite_desc_txt(raw, canvas_w, canvas_h)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_STORED
            zi.external_attr = info.external_attr
            zout.writestr(zi, raw)
    tmp.replace(path)
    stamp.write_text(f"{in_hash}:{sha256_file(path)[:24]}\n", encoding="utf-8")
    patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
    return count

def process_tar(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    stamp = path.with_name(path.name + ".doha-stamp")
    if not orig.is_file():
        shutil.copy2(path, orig)
    in_hash = bootanim_input_hash(orig)
    if stamp.is_file() and path.is_file():
        expected = f"{in_hash}:{sha256_file(path)[:24]}"
        if stamp.read_text(encoding="utf-8", errors="ignore").strip() == expected:
            patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
            return -1
    tmp = path.with_name(path.name + ".tmp")
    mode_w = "w:gz" if path.name.endswith((".tar.gz", ".tgz")) else "w"
    union_bbox = None
    img_names = []
    with tarfile.open(orig, "r:*") as tin:
        for m in tin.getmembers():
            if m.isfile() and m.name.lower().endswith((".png", ".jpg", ".jpeg")):
                img_names.append(m.name)
                im = Image.open(io.BytesIO(tin.extractfile(m).read()))
                if im.width >= 180 and im.height >= 180:
                    union_bbox = merge_bbox(union_bbox, nonblack_bbox(im))
    intro_map, intro_total = build_intro_index(img_names)
    anim_cache = {}
    count = 0
    with tarfile.open(orig, "r:*") as tin, tarfile.open(tmp, mode_w) as tout:
        for m in tin.getmembers():
            if m.isfile():
                raw = tin.extractfile(m).read()
                low_name = m.name.lower()
                if low_name.endswith((".png", ".jpg", ".jpeg")):
                    raw = stamp_image_bytes(raw, m.name, union_bbox, anim_cache, intro_map.get(m.name), intro_total)
                    count += 1
                elif os.path.basename(low_name) == "desc.txt":
                    raw = rewrite_desc_txt(raw, canvas_w, canvas_h)
                ti = tarfile.TarInfo(m.name)
                ti.size = len(raw)
                ti.mode = m.mode
                ti.mtime = m.mtime
                tout.addfile(ti, io.BytesIO(raw))
            else:
                tout.addfile(m)
    tmp.replace(path)
    stamp.write_text(f"{in_hash}:{sha256_file(path)[:24]}\n", encoding="utf-8")
    patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
    return count

search_dirs = [
    src_root / "vendor" / "addons" / "prebuilt" / "bootanimation",
    src_root / "vendor" / "lineage" / "bootanimation",
    src_root / "vendor" / "crdroid" / "bootanimation",
]
targets = []
for d in search_dirs:
    if not d.is_dir():
        continue
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.name.endswith((".doha-orig", ".doha-stamp")):
            continue
        low = p.name.lower()
        if low.endswith((".tar", ".tar.gz", ".tgz")) and "bootanimation" in low:
            targets.append(("tar", p))
        elif low.endswith(".zip") and ("1080" in low or low == "bootanimation.zip"):
            targets.append(("zip", p))

if not targets:
    print("build.sh: no crDroid bootanimation archive found to stamp; skipping")
else:
    for kind, p in targets:
        n = process_tar(p) if kind == "tar" else process_zip(p)
        if n < 0:
            print(f"build.sh: bootanimation already stamped (unchanged) in {p.relative_to(src_root)}")
        else:
            _, _f1 = load_font(FONT_SCRIPT_CANDS, 40)
            print(f"build.sh: stamped {n} bootanimation frame(s) ({canvas_w}x{canvas_h}, logo {int(round(logo_scale*100))}%, font={os.path.basename(_f1)}, color gradient) in {p.relative_to(src_root)} ('{line1}' / '{line2}')")
