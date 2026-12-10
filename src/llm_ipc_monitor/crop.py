"""通知截图：在整幅画面上把检测目标框出来。

推送的是**完整画面 + 检测框**，而不是裁剪出的一小块——
裁剪后看不出目标在画面里的位置和上下文。
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from llm_ipc_monitor.domain import Box

__all__ = ["annotate_boxes", "crop_to_box"]

BOX_COLOR = (59, 130, 246)
BOX_WIDTH = 3
LABEL_HEIGHT = 18


def annotate_boxes(image_bytes: bytes, boxes: tuple[Box, ...]) -> bytes:
    """在整幅画面上画出所有检测框，返回 JPEG 字节。"""
    with Image.open(io.BytesIO(image_bytes)) as image:
        canvas = image.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        width, height = canvas.size
        for box in boxes:
            left = int(max(0.0, min(1.0, box[0])) * width)
            top = int(max(0.0, min(1.0, box[1])) * height)
            right = int(max(0.0, min(1.0, box[2])) * width)
            bottom = int(max(0.0, min(1.0, box[3])) * height)
            if right <= left or bottom <= top:
                continue
            draw.rectangle((left, top, right, bottom), outline=BOX_COLOR, width=BOX_WIDTH)
        buffer = io.BytesIO()
        canvas.save(buffer, format="JPEG", quality=85)
        return buffer.getvalue()


def crop_to_box(image_bytes: bytes, box: Box) -> bytes:
    """把归一化坐标的框换算成像素并裁剪，返回 JPEG 字节。

    仅在显式开启裁剪模式时使用；默认推送的是带框的整幅画面。
    """
    with Image.open(io.BytesIO(image_bytes)) as image:
        width, height = image.size
        left = int(max(0.0, min(1.0, box[0])) * width)
        top = int(max(0.0, min(1.0, box[1])) * height)
        right = int(max(0.0, min(1.0, box[2])) * width)
        bottom = int(max(0.0, min(1.0, box[3])) * height)
        if right <= left or bottom <= top:
            raise ValueError(f"裁剪框无效：{box}")
        cropped = image.crop((left, top, right, bottom)).convert("RGB")
        buffer = io.BytesIO()
        cropped.save(buffer, format="JPEG")
        return buffer.getvalue()
