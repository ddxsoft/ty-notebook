"""子进程环境键脱敏转储，用于验证隔离环境未继承业务配置。"""

import json
import os

print(json.dumps(sorted(os.environ.keys()), ensure_ascii=False))
