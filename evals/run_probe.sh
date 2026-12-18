#!/bin/sh
# 仅提取指定键，不将用户配置当 Shell 命令执行。
set -eu
case "${1-}" in
  openai) name=OPENAI_API_KEY ;;
  deepseek) name=DEEPSEEK_API_KEY ;;
  *) echo "usage: sh evals/run_probe.sh openai|deepseek"; exit 2 ;;
esac
if [ -f .env ]; then
  value=$(sed -n "s/^${name}=//p" .env)
  if [ -n "$value" ]; then export "$name=$value"; fi
fi
exec .venv/bin/python -m evals.model_probe --live "$1"
