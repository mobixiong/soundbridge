import os
import sys

# 作为顶层脚本运行时，.gui 这种相对导入不成立；
# 把本目录加入 sys.path 后改用包内绝对导入。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from soundbridge.gui import main  # noqa: E402

raise SystemExit(main())
