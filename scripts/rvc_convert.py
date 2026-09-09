"""RVC 音色转换命令行工具 —— 由主程序通过 subprocess 调用"""

import sys
import os
import argparse
import numpy as np

# 项目根目录
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_SCRIPT_DIR)

# 执行实际转换
def main():
    parser = argparse.ArgumentParser(description="RVC Voice Conversion")
    parser.add_argument("input", help="Input WAV file path")
    parser.add_argument("output", help="Output WAV file path")
    parser.add_argument("--f0", type=int, default=0, help="F0 shift in semitones")
    args = parser.parse_args()

    # 加载 RVC 服务模块
    sys.path.insert(0, os.path.join(_PROJECT_ROOT, "src", "services"))
    from rvc_service import convert_file

    success = convert_file(args.input, args.output, args.f0)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
