"""兼容开发入口：使用统一品牌成品缩放，不再生成旧球拍图案。普通用户无需运行。"""
from io import BytesIO
from pathlib import Path


def create_icon(size):
    from PIL import Image
    if size <= 0:
        raise ValueError("图标尺寸必须为正数")
    source = Path(__file__).resolve().parents[1] / "static" / "pwa" / "icon-512.png"
    with Image.open(source) as image:
        output = BytesIO()
        image.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS).save(output, format="PNG")
        return output.getvalue()


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "static" / "pwa"
    for size in (192, 512):
        (target / f"icon-{size}.png").write_bytes(create_icon(size))
