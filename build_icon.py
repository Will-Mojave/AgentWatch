# -*- coding: utf-8 -*-
"""生成多尺寸 agentwatch.ico（打包 exe 与托盘共用同一套图形逻辑）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from agentwatch import make_icon_image  # noqa: E402

img = make_icon_image(256)
out = os.path.join(HERE, "agentwatch.ico")
img.save(out, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.save(os.path.join(HERE, "icon-preview.png"))
print("saved", out, os.path.getsize(out))
