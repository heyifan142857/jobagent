#!/usr/bin/env bash
#
# clear_user_data.sh — 清理 JobAgent 所有本地用户数据
#
# 删除内容：
#   1. SQLite 数据库中的聊天记录、简历、用户画像、匹配报告、面试记录等
#   2. ChromaDB 向量数据库（RAG 知识库缓存）
#   3. 所有日志文件（含 agent-execution.jsonl 中的 PII 数据）
#   4. 内存中的草稿会话（重启后端）
#   5. Claude 项目记忆（本地缓存）
#
# 使用方法:
#   ./scripts/clear_user_data.sh              # 逐项确认
#   ./scripts/clear_user_data.sh --force      # 强制模式，全删不确认
#   ./scripts/clear_user_data.sh --dry-run    # 干跑模式，只显示不执行
#

set -euo pipefail

# ---------- 颜色 ----------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

# ---------- 路径配置 ----------
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DB_PATH="${PROJECT_DIR}/agent-service/jobagent-python.db"
CHROMA_DIR="${PROJECT_DIR}/agent-service/rag/chroma"
LOG_DIR="${PROJECT_DIR}/agent-service/logs"
MEMORY_DIR="${HOME}/.claude/projects/-home-azote-Codes-JobAgent/memory"

# ---------- 模式 ----------
FORCE=false
DRY_RUN=false
for arg in "$@"; do
    case "$arg" in
        --force)   FORCE=true ;;
        --dry-run) DRY_RUN=true ;;
    esac
done

echo -e "${CYAN}🧹 JobAgent 用户数据清理工具${NC}"
echo "================================"
echo "项目目录: $PROJECT_DIR"
echo ""
$DRY_RUN && echo -e "${YELLOW}🔍 [干跑模式] 只显示要删除的内容，不实际执行${NC}" && echo ""

# ---------- 辅助函数 ----------
confirm() {
    local label="$1"
    if $FORCE; then
        return 0
    fi
    echo ""
    echo -e "${YELLOW}❓ 要清理「${label}」吗？${NC}"
    read -r -p "   (y/N) " answer
    [[ "$answer" == "y" || "$answer" == "Y" ]]
}

run_or_dry() {
    local desc="$1"
    shift
    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} $desc"
    else
        "$@"
    fi
}

# ============================================================
# 1. SQLite 数据库
# ============================================================
echo ""
echo -e "${CYAN}━━━ [1/5] SQLite 数据库 ━━━${NC}"
echo "  存储: 聊天记录、简历、用户画像、匹配报告、面试记录、工具调用日志"

if [ ! -f "$DB_PATH" ]; then
    echo -e "     ${YELLOW}⏭️  数据库文件不存在，跳过${NC}"
elif confirm "SQLite 数据库（聊天记录 + 简历 + 画像 + 匹配 + 面试 + 日志）"; then
    DB_SIZE=$(du -h "$DB_PATH" | cut -f1)
    echo "     数据库: $DB_PATH (${DB_SIZE})"

    SQL_COMMANDS=$(cat <<'SQL'
DELETE FROM interview_turn;
DELETE FROM interview_session;
DELETE FROM match_report;
DELETE FROM resume_asset;
DELETE FROM candidate_profile;
DELETE FROM user_profile_event;
DELETE FROM user_portrait;
DELETE FROM user_profile;
DELETE FROM tool_call_log;
DELETE FROM conversation_session;
DELETE FROM rag_collection_config;
DELETE FROM rag_import_task;
DELETE FROM agent_tool_config;
SQL
    )

    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} 将要清空 13 张用户数据表"
        echo "     表清单: interview_turn, interview_session, match_report,"
        echo "             resume_asset, candidate_profile, user_profile_event,"
        echo "             user_portrait, user_profile, tool_call_log,"
        echo "             conversation_session, rag_collection_config,"
        echo "             rag_import_task, agent_tool_config"
    else
        echo -n "     清空数据表... "
        sqlite3 "$DB_PATH" <<< "$SQL_COMMANDS"
        echo -e "${GREEN}✅ 完成${NC}"
        echo -n "     收缩数据库文件... "
        sqlite3 "$DB_PATH" "VACUUM;"
        echo -e "${GREEN}✅ 完成${NC}"
    fi
else
    echo -e "     ${YELLOW}⏭️  跳过${NC}"
fi

# ============================================================
# 2. ChromaDB 向量数据库
# ============================================================
echo ""
echo -e "${CYAN}━━━ [2/5] ChromaDB 向量数据库 ━━━${NC}"
echo "  存储: RAG 知识库缓存（面试知识、技术文档的向量索引）"

if [ ! -d "$CHROMA_DIR" ]; then
    echo -e "     ${YELLOW}⏭️  ChromaDB 目录不存在，跳过${NC}"
elif confirm "ChromaDB 向量数据库（RAG 知识库缓存）"; then
    CHROMA_SIZE=$(du -sh "$CHROMA_DIR" 2>/dev/null | cut -f1)
    echo "     目录: $CHROMA_DIR (${CHROMA_SIZE})"

    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} 将要删除 ChromaDB 目录及其所有内容"
    else
        echo -n "     删除 ChromaDB 目录... "
        rm -rf "$CHROMA_DIR"
        echo -e "${GREEN}✅ 完成${NC}"
        echo -e "     ${GREEN}ℹ️  应用重启后会自动重建空目录${NC}"
    fi
else
    echo -e "     ${YELLOW}⏭️  跳过${NC}"
fi

# ============================================================
# 3. 日志文件
# ============================================================
echo ""
echo -e "${CYAN}━━━ [3/5] 日志文件 ━━━${NC}"
echo "  存储: 应用日志、代理执行日志（含对话摘要和用户画像信息）"

if [ ! -d "$LOG_DIR" ]; then
    echo -e "     ${YELLOW}⏭️  日志目录不存在，跳过${NC}"
elif confirm "所有日志文件（含 agent-execution.jsonl 中可能含有的 PII 数据）"; then
    LOG_COUNT=$(find "$LOG_DIR" -type f \( -name "*.log*" -o -name "*.jsonl" \) 2>/dev/null | wc -l)
    LOG_SIZE=$(du -sh "$LOG_DIR" 2>/dev/null | cut -f1)
    echo "     目录: $LOG_DIR ($LOG_COUNT 个文件，共 ${LOG_SIZE})"

    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} 将要删除以下文件:"
        find "$LOG_DIR" -type f \( -name "*.log*" -o -name "*.jsonl" \) -exec echo "       - {}" \;
    else
        echo -n "     删除日志文件... "
        find "$LOG_DIR" -type f \( -name "*.log*" -o -name "*.jsonl" \) -delete
        echo -e "${GREEN}✅ 完成${NC}"
        echo -n "     重建占位文件（让日志系统继续写入）... "
        : > "${LOG_DIR}/agent-execution.jsonl" 2>/dev/null || true
        echo -e "${GREEN}✅ 完成${NC}"
    fi
else
    echo -e "     ${YELLOW}⏭️  跳过${NC}"
fi

# ============================================================
# 4. 内存中的草稿会话
# ============================================================
echo ""
echo -e "${CYAN}━━━ [4/5] 内存中的草稿会话 ━━━${NC}"
echo "  存储: resume.py 中 _draft_sessions 字典（重启后端后自动消失）"

if confirm "草稿会话（重启后端服务以清理内存数据）"; then
    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} 将要重启后端服务"
    else
        echo -n "     停止当前后端进程... "
        pkill -f 'uvicorn.*app.main' 2>/dev/null && echo -e "${GREEN}✅ 已停止${NC}" || echo -e "${YELLOW}⚠️  未发现运行中的后端${NC}"
        echo -n "     启动后端服务... "
        cd "${PROJECT_DIR}/agent-service" && nohup .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > /dev/null 2>&1 &
        echo -e "${GREEN}✅ 已启动 (PID $!)${NC}"
        echo -e "     ${GREEN}ℹ️  等待几秒后即可使用${NC}"
    fi
else
    echo -e "     ${YELLOW}⏭️  跳过${NC}"
    echo -e "     提示：如需手动重启，运行:"
    echo "       pkill -f 'uvicorn.*app.main' 2>/dev/null"
    echo "       cd ${PROJECT_DIR}/agent-service && .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 &"
fi

# ============================================================
# 5. Claude 项目记忆
# ============================================================
echo ""
echo -e "${CYAN}━━━ [5/5] Claude 项目记忆 ━━━${NC}"
echo "  存储: Claude Code 会话间持久化的项目相关记忆"

if [ ! -d "$MEMORY_DIR" ] || [ -z "$(find "$MEMORY_DIR" -maxdepth 1 -name '*.md' 2>/dev/null -print -quit)" ]; then
    echo -e "     ${YELLOW}⏭️  无记忆文件，跳过${NC}"
elif confirm "Claude 项目记忆文件"; then
    if $DRY_RUN; then
        echo -e "     ${YELLOW}[干跑]${NC} 将要删除以下文件:"
        ls -1 "$MEMORY_DIR"/*.md 2>/dev/null | while read -r f; do
            echo "       - $(basename "$f")"
        done
    else
        echo -n "     删除记忆文件... "
        rm -f "$MEMORY_DIR"/*.md 2>/dev/null
        echo -e "${GREEN}✅ 完成${NC}"
    fi
else
    echo -e "     ${YELLOW}⏭️  跳过${NC}"
fi

# ============================================================
# 汇总
# ============================================================
echo ""
echo "================================"
if $DRY_RUN; then
    echo -e "${YELLOW}🔍 干跑完成！以上是将要删除的内容。${NC}"
    echo "   确认后运行: ./scripts/clear_user_data.sh"
    echo "   或直接全删: ./scripts/clear_user_data.sh --force"
else
    echo -e "${GREEN}✅ 清理完成！${NC}"
    echo ""
    echo "如果前端已打开，刷新页面或重新登录以反映变更。"
fi
echo "================================"
