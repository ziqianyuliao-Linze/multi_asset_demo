#!/usr/bin/env bash
# 2号 · 决策机制分析一键复现（四步串行，写入独立输出目录，全程留痕）
# 用法：./run_all.sh <解压后的冻结包目录> [输出目录，默认 ./deliverables]
# 注意：不接受 zip，请先解压（unzip stage5_live_2015-2026.zip -d stage5_live_2015-2026）
set -uo pipefail

PKG="${1:?用法: ./run_all.sh <解压后的冻结包目录> [输出目录]}"
if [ ! -d "$PKG" ]; then
  echo "错误：--package 必须是解压后的目录，收到：$PKG" >&2
  echo "请先解压：unzip stage5_live_2015-2026.zip -d stage5_live_2015-2026" >&2
  exit 2
fi
OUT="${2:-./deliverables}"
mkdir -p "$OUT"
LOG="$OUT/run_log.txt"
: > "$LOG"

say() { echo "$@" | tee -a "$LOG"; }
run() {
  local name="$1"; shift
  say ""
  say "===== [$name] ====="
  say "\$ $*"
  "$@" 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  say "[exit_code=$rc] $name"
  return $rc
}

say "决策机制分析 · 完整复现日志"
say "生成时间(本地): $(date '+%Y-%m-%d %H:%M:%S %Z')"
say "主机: $(uname -srm)"
say "Python: $(python3 -V 2>&1)"
say "包目录: $(python3 - <<'PY'
import pandas, numpy, scipy, openpyxl, docx, matplotlib
print(f"pandas {pandas.__version__} | numpy {numpy.__version__} | scipy {scipy.__version__} | openpyxl {openpyxl.__version__} | python-docx {docx.__version__ if hasattr(docx,'__version__') else 'n/a'} | matplotlib {matplotlib.__version__}")
PY
)"
say "冻结包: $PKG"
say "输出目录: $OUT"
say "包文件数: $(find "$PKG" -type f | wc -l)（期望 571）"
say "包总字节: $(python3 -c "
import glob,os,sys
p=sys.argv[1]
print(sum(os.path.getsize(f) for f in glob.glob(os.path.join(p,'**','*'),recursive=True) if os.path.isfile(f)))
" "$PKG")（期望 35080379）"
say "目录树哈希: $(python3 -c "
import glob,os,hashlib,sys
p=sys.argv[1]
fs=sorted(f for f in glob.glob(os.path.join(p,'**','*'),recursive=True) if os.path.isfile(f))
lines=[]
for f in fs:
    rel=os.path.relpath(f,p).replace(os.sep,'/')
    lines.append(f'{rel}\t{hashlib.sha256(open(f,\"rb\").read()).hexdigest()}\t{os.path.getsize(f)}')
print(hashlib.sha256('\n'.join(lines).encode()).hexdigest())
" "$PKG")（期望 664950cd…2265）"
say "脚本 SHA-256:"
for f in decision_mechanism_analysis.py make_charts.py build_deliverables.py integrity_check.py; do
  say "  $(sha256sum "$f" | awk '{print $1}')  $f"
done

rc_all=0
run "① 装载+完整性检查+统计表" python3 decision_mechanism_analysis.py --package "$PKG" --outdir "$OUT" || rc_all=1
run "② 独立复核（结构+主表逐字段，产出 stats_0c/0d）" python3 integrity_check.py --package "$PKG" --dir "$OUT" || rc_all=1
run "③ 图表" python3 make_charts.py --dir "$OUT" || rc_all=1
run "④ 统计表+报告（含表0c）" python3 build_deliverables.py --dir "$OUT" --outdir "$OUT" || rc_all=1

say ""
say "===== [⑤ 归档案例文档] ====="
if [ -f 典型决策案例.md ]; then
  cp 典型决策案例.md "$OUT"/ && say "已归档: 典型决策案例.md ($(sha256sum 典型决策案例.md | awk '{print $1}'))"
else
  say "未找到 典型决策案例.md（跳过）"
fi

say ""
say "===== 产物 SHA-256 ====="
( cd "$OUT" && sha256sum *.csv *.json *.xlsx *.docx *.png 2>/dev/null | sort -k2 ) | tee -a "$LOG"

say ""
say "===== 结论 ====="
if [ "$rc_all" -eq 0 ]; then
  say "四步全部 exit 0，完整性检查与报告数字核对均通过。"
else
  say "存在非 0 退出码，请查看上文。"
fi
say "日志文件: $LOG"
exit $rc_all
