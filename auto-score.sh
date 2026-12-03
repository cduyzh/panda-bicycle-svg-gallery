#!/bin/bash
set -e

echo "=> 1. 检查是否有待评分的新作品..."
if python3 scoring.py audit >/dev/null 2>&1; then
  echo "当前没有发现需要打分的新 SVG 文件。"
  exit 0
fi

WORK_DIR="work/auto-scoring-$(date +%s)"
echo "=> 2. 生成打分计划到 $WORK_DIR ..."
python3 scoring.py prepare --out "$WORK_DIR"

echo "=> 3. 抓取 SVG 各时间点画面..."
node /Users/hobby/.codex/tools/browser-qa/capture.mjs "$WORK_DIR/capture-plan.json"

echo "=> 4. 召唤大模型进行视觉评审与打分..."
# 使用 Antigravity CLI (agy) 让大模型作为阅卷人，补充完 review.json
agy --prompt "请读取 $WORK_DIR/review.json 和 $WORK_DIR/frames/ 下的截图以及对应 SVG 源码，严格依据 scoring.json (v2.1) 的 13 项、100 分总量与 25/30/25/20 四维满分评审，直接在 $WORK_DIR/review.json 里填写所有空评分。按绝对标准分为80–100、60–79、40–59、20–39、0–19五档，不设配额，不按分布、模型名、文件体积、元素/动画/<use>数量推分。90分以上必须同时满足视觉维度C至少20/25、C3至少5/7。C3按公开锚点评价：3–4分表示协调但较常见、套版感较强；5分以上须有清晰且一致的艺术方向与成熟完成度；评价可见风格，不推测创作者是否使用AI。必须核对 SVG/XML 有效性、结构与内部引用、viewBox/渲染、车架机械关系、重心支撑与握把/踏板接触、车轮与曲柄/腿部相位和轮地速度方向；严禁仅凭离散帧辐条频闪误判倒转。结合多时间截图检查首帧、接缝、场景动势、构图、配色、层次、细节精修和整体风格是否成熟或显得模板化。填写 `comment` 至少三句，并明确包含“技术与物理依据”“视觉审美判断”“主要扣分项”，视觉段还须直接判断模板化/套版程度；提供具体验证事实和直观观感；四维 `notes` 每项不少于8字，另填实际评审人 `reviewer`。不得假称进行了连续播放或跨浏览器验收。完成后覆写 $WORK_DIR/review.json 并退出。"

echo "=> 5. 应用分数并自校验..."
python3 scoring.py apply "$WORK_DIR/review.json"
python3 scoring.py audit
python3 -m unittest discover -s tests

echo "=> 6. 自动化流程已完成，新评分已生效到本地网页并同步远程。"
git add .
git commit -m "feat: Auto update svg scores"
git push
