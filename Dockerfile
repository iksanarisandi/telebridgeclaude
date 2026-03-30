FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Claude Code CLI
RUN apt-get update && apt-get install -y nodejs npm && \
    npm install -g @anthropic-ai/claude-code && \
    apt-get clean

COPY bot.py .
COPY .env.example .env.example

CMD ["python", "bot.py"]
