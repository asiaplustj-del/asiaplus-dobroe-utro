"""
Точка кадрирования фото для рамки главной новости (936×560, background-size:cover + «кен-бёрнс» ×1.14).
Ищет лица (OpenCV Haar: анфас + профиль) и подбирает background-position так, чтобы голова целиком
(с волосами/макушкой и запасом сверху) попала в кадр; transform-origin ставится на макушку, чтобы наезд
не уводил голову за верхний край. Лиц нет — вертикальные/квадратные фото кадрируются по верхней трети.
    python3 focus.py img/n1.jpg      → печатает {"pos": "50.0% 12.3%", "origin": "...", "faces": N}
В news.json у пункта можно задать "pos" вручную ("50% 15%") — тогда автоматика пропускается.
"""
import json, pathlib, sys
import cv2

W, H = 936, 560            # рамка .photo в khabar.html
PAD = 36                   # запас над макушкой, px рамки (наезд ×1.14 + сдвиг −12 px)


HAAR = pathlib.Path(__file__).resolve().parent / "haar"   # каскады лежат в наборе: в OpenCV 5 их нет


def _faces(gray):
    d = str(HAAR) + "/" if (HAAR / "haarcascade_frontalface_default.xml").exists() else cv2.data.haarcascades
    h, w = gray.shape
    mn = max(24, int(min(w, h) * 0.05))
    out = []
    for name, flip in (("haarcascade_frontalface_default.xml", False), ("haarcascade_frontalface_alt2.xml", False),
                       ("haarcascade_profileface.xml", False), ("haarcascade_profileface.xml", True)):
        g = cv2.flip(gray, 1) if flip else gray
        for (x, y, fw, fh) in cv2.CascadeClassifier(d + name).detectMultiScale(g, 1.1, 6, minSize=(mn, mn)):
            if flip:
                x = w - x - fw
            out.append((int(x), int(y), int(fw), int(fh)))
    if not out:
        return []
    # оставляем крупные (≥ 35% площади самого большого) — мелкие лица в толпе на фоне не в счёт
    big = max(f[2] * f[3] for f in out)
    out = [f for f in out if f[2] * f[3] >= big * 0.35]
    # убираем дубли от разных каскадов
    res = []
    for f in sorted(out, key=lambda f: -f[2] * f[3]):
        cx, cy = f[0] + f[2] / 2, f[1] + f[3] / 2
        if all(abs(cx - (r[0] + r[2] / 2)) > r[2] * .5 or abs(cy - (r[1] + r[3] / 2)) > r[3] * .5 for r in res):
            res.append(f)
    return res


def focus(path, bw=W, bh=H):
    img = cv2.imread(str(path))
    if img is None:
        return {"pos": "50% 30%", "origin": "50% 30%", "faces": 0}
    ih, iw = img.shape[:2]
    k = min(1.0, 1200 / max(iw, ih))
    gray = cv2.equalizeHist(cv2.cvtColor(cv2.resize(img, (int(iw * k), int(ih * k))) if k < 1 else img, cv2.COLOR_BGR2GRAY))
    faces = [(x / k, y / k, w / k, h / k) for x, y, w, h in _faces(gray)]
    s = max(bw / iw, bh / ih)                      # масштаб cover
    sw, sh = iw * s, ih * s
    exx, exy = sw - bw, sh - bh                    # сколько обрезается по осям
    if faces:
        x0 = min(f[0] for f in faces); x1 = max(f[0] + f[2] for f in faces)
        top = min(f[1] - f[3] * .45 for f in faces)          # макушка: Haar берёт от бровей — добавляем лоб/волосы
        bot = max(f[1] + f[3] * 1.15 for f in faces)         # подбородок
        cx = (x0 + x1) / 2 * s
        # по вертикали: голова в верхних ~40% рамки, но макушка не выше PAD
        oy = min(max(0, (top + bot) / 2 * s - bh * .40), exy)
        if top * s - oy < PAD:
            oy = max(0, top * s - PAD)
        ox = min(max(0, cx - bw / 2), exx)
        ory = max(0.0, top * s - oy)                         # origin — на макушке
        orx = cx - ox
        # лицо (брови–подбородок) не должно выходить за рамку; голова, упёртая в верх самого фото, — тоже сигнал
        cut = any(f[1] * s - oy < 0 or (f[1] + f[3]) * s - oy > bh or f[0] * s - ox < -f[2] * s * .3
                  or (f[0] + f[2]) * s - ox > bw + f[2] * s * .3 for f in faces)
        tight = any(f[1] - f[3] * .25 < 0 for f in faces)
    else:
        ox = exx / 2
        oy = exy * (0.25 if ih >= iw * 0.9 else 0.4)        # без лиц: вертикальные/квадратные — верх, остальные чуть выше центра
        orx, ory = bw / 2, bh * .3
        cut = tight = False
    px = 50.0 if exx < 1 else ox / exx * 100
    py = 50.0 if exy < 1 else oy / exy * 100
    return {"pos": f"{px:.1f}% {py:.1f}%", "origin": f"{orx / bw * 100:.1f}% {ory / bh * 100:.1f}%", "faces": len(faces),
            "warn": "лицо не влезает в рамку" if cut else "голова упирается в верх самого фото (уже обрезана?)" if tight else ""}


def prepare(it, base, outdir):
    """Для пункта news.json: «crop» [x0,y0,x1,y1] в долях исходника (убрать плашки/логотипы по бокам и снизу) →
    вырезка в outdir; затем «pos»/«origin» по лицам, если не заданы вручную. Возвращает отчёт для печати."""
    src = (base / it["img"]).resolve()
    if not src.exists():
        it["img"] = ""; return {"img": "нет файла"}
    if it.get("crop"):
        im = cv2.imread(str(src)); h, w = im.shape[:2]; x0, y0, x1, y1 = it["crop"]
        outdir.mkdir(parents=True, exist_ok=True)
        dst = outdir / f"crop_{src.stem}.jpg"
        cv2.imwrite(str(dst), im[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)], [cv2.IMWRITE_JPEG_QUALITY, 95])
        src = dst
    f = focus(src)
    manual = "pos" in it
    it.setdefault("pos", f["pos"]); it.setdefault("origin", it["pos"] if manual else f["origin"])
    it["img"] = src.as_uri()
    return {"file": src.name, **f, "pos_used": it["pos"]}


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, json.dumps(focus(p), ensure_ascii=False))
