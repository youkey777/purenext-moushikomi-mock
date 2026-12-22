"""モック(index.html)を実際に操作して全ページを撮り、screens/ を作り直す。モックを直したら実行する。"""
import io, json, shutil, zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "screens"
PAY = [("card", "クレカ"), ("bank", "口座振替")]
ROUTES = [
    ("1", "①通販用リンク", "①通販", None),
    ("2", "②訪販用リンク", "②訪販", [("electronic", "電子で受け取る", "電子"), ("paper", "紙で受け取る", "紙")]),
    ("3", "③A社用・通信販売", "③A社通販", None),
    ("4", "④A社用・訪問販売", "④A社訪販", [("electronic", "A 電子で受け取る", "A電子"), ("paper", "B 今すぐに紙で書面が欲しい", "B紙")]),
]
HEAD = ["product", "option", "customer", "address", "method", "delivery", "confirm", "terms"]
NUMBERED = ["consent", "third", "settle", "pending", "number", "complete"]
TITLES = {
    "product": "製品の選択", "option": "オプションの選択", "customer": "お客様情報の入力", "address": "ご契約者住所",
    "method": "お支払い方法の選択", "delivery": "配送先情報の入力", "confirm": "ご注文内容の確認",
    "terms": "同意・注意事項の確認", "consent": "電子交付の承諾", "third": "第三者のメールアドレス（小窓）",
    "settle": "決済", "pending": "まだ完了ではありません", "number": "契約番号入力",
    "goodbye": "お申し込みをお受けできない画面", "legal": "特定商取引法に基づく表記（小窓）",
}
PICKS = {"product": ["color=white", "plan=five"], "option": ["support=yes"], "customer": ["kind=person"],
         "delivery": ["setup=no", "ship=same", "noDate=yes"], "terms": ["terms=yes"]}
CSS = ".sample,.screens-link{display:none!important} *{caret-color:transparent!important}"


def expected(route, doc):
    if route == "4" and doc == "paper":
        return HEAD + ["goodbye", "legal"]
    if route == "4" or (route == "2" and doc == "electronic"):
        return HEAD + NUMBERED + ["legal"]
    return HEAD + ["settle", "complete", "legal"]


def shoot(page, route, pay, doc, folder, prefix):
    page.click(f"#tab-{route}")
    shots, saves, pool = [], [], ThreadPoolExecutor(3)

    def snap(view, full=True):
        no = f"{len(shots) + 1:02d}"
        title = "完了画面（" + page.inner_text("#screen h2") + "）" if view == "complete" else TITLES[view]
        file = f"{prefix}_{no}_{title}.png"
        page.mouse.move(0, 0)
        page.evaluate("document.activeElement.blur(); window.scrollTo(0, 0)")
        image = Image.open(io.BytesIO(page.screenshot(full_page=full))).convert("RGB")
        saves.append(pool.submit(lambda: image.quantize(256, dither=Image.Dither.NONE).save(folder / file, optimize=True)))
        shots.append({"no": no, "title": title, "file": file, "path": (folder / file).relative_to(OUT).as_posix(),
                      "w": image.width, "h": image.height})

    seen = []
    while True:
        view = page.get_attribute("#screen", "data-view")
        seen.append(view)
        picks = PICKS.get(view, []) + ([f"payment={pay}"] if view == "method" else []) + ([f"document={doc}"] if view == "terms" and doc else [])
        for pick in picks:
            name, value = pick.split("=")
            if name == "noDate" and route in "34":  # A社用には配送希望日の欄が無い
                continue
            page.check(f'#screen input[name="{name}"][value="{value}"]')
        snap(view)
        if view == "consent":
            page.click("[data-action=third]")
            snap("third", full=False)
            seen.append("third")
            page.click("#third-dialog [data-action=close]")
        if not page.query_selector("#top-next"):
            break
        page.click("#top-next")
    page.click("[data-action=legal]")
    snap("legal", full=False)
    seen.append("legal")
    page.click("#legal-dialog [data-action=close]")
    for save in saves:
        save.result()
    pool.shutdown()
    assert seen == expected(route, doc), (route, pay, doc, seen)
    return shots


def pack(node, folder, label):
    files = sorted(folder.rglob("*.png"))
    node["count"] = len(files)
    node["zip"] = f"zip/{label}.zip"
    with zipfile.ZipFile(OUT / node["zip"], "w", zipfile.ZIP_STORED) as archive:
        for file in files:
            archive.write(file, Path(label) / file.relative_to(folder))


def build_route(spec):
    route, name, short, docs = spec
    base = OUT / "images" / name
    route_node = {"key": route, "name": name, "folders": []}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 760}, device_scale_factor=2, locale="ja-JP", timezone_id="Asia/Tokyo")
        page.set_default_timeout(8000)
        page.goto((BASE / "index.html").as_uri())
        page.add_style_tag(content=CSS)
        for pay, pay_name in PAY:
            folder = base / pay_name
            node = {"key": pay, "name": pay_name}
            if docs:
                node["folders"] = []
                for doc, doc_name, doc_short in docs:
                    sub = folder / doc_name
                    sub.mkdir(parents=True)
                    child = {"key": doc, "name": doc_name, "shots": shoot(page, route, pay, doc, sub, f"{short}_{pay_name}_{doc_short}")}
                    pack(child, sub, f"{name}_{pay_name}_{doc_name}")
                    node["folders"].append(child)
            else:
                folder.mkdir(parents=True)
                node["shots"] = shoot(page, route, pay, None, folder, f"{short}_{pay_name}")
            pack(node, folder, f"{name}_{pay_name}")
            route_node["folders"].append(node)
        browser.close()
    pack(route_node, base, name)
    return route_node


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "zip").mkdir(parents=True)
    with ProcessPoolExecutor(len(ROUTES)) as pool:
        top = {"name": "すべてのルート", "folders": list(pool.map(build_route, ROUTES))}
    pack(top, OUT / "images", "PureNext申し込みフォーム_全ページのスクショ")
    template = (BASE / "tools" / "viewer.html").read_text(encoding="utf-8")
    (OUT / "index.html").write_text(template.replace("/*DATA*/null", json.dumps(top, ensure_ascii=False)), encoding="utf-8", newline="\n")
    print(top["count"], "枚", [(n["name"], n["count"]) for n in top["folders"]])


if __name__ == "__main__":
    main()
