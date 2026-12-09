"""用 Edge 无头模式把 SVG 渲染成 PNG，便于肉眼比对。"""
import os, subprocess, sys, tempfile, shutil

EDGE = r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"

def render(svg_path, png_path, w=1200, h=900):
    svg_path = os.path.abspath(svg_path)
    png_path = os.path.abspath(png_path)
    # 包一层 HTML，白底、等比铺满
    html = f"""<!doctype html><meta charset=utf-8>
<style>html,body{{margin:0;background:#fff}}img{{width:100%;display:block}}</style>
<img src="file:///{svg_path.replace(os.sep,'/')}">"""
    tmp = png_path + ".html"
    open(tmp, "w", encoding="utf-8").write(html)
    prof = tempfile.mkdtemp()
    cmd = [EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=1", f"--window-size={w},{h}",
           f"--user-data-dir={prof}", f"--screenshot={png_path}",
           "file:///" + tmp.replace(os.sep, "/")]
    subprocess.run(cmd, timeout=90, capture_output=True)
    shutil.rmtree(prof, ignore_errors=True)
    os.remove(tmp)
    return os.path.exists(png_path)

if __name__ == "__main__":
    print(render(sys.argv[1], sys.argv[2],
                 int(sys.argv[3]) if len(sys.argv) > 3 else 1200,
                 int(sys.argv[4]) if len(sys.argv) > 4 else 900))
