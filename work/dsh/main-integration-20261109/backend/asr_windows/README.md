# Windows 原生 ASR

Python 3.11 venv 需已有 torch / funasr；不需要新增依赖。
以下命令在 PowerShell 运行，令牌文件仅授权给服务和后端运行账户读取。

```powershell
New-Item -ItemType Directory -Force C:\A1\asr | Out-Null
C:\A1\asr-venv\Scripts\python.exe -c "import pathlib,secrets; pathlib.Path(r'C:\A1\asr\token.txt').write_text(secrets.token_hex(32), encoding='ascii')"
$env:A1_ASR_MODEL_DIR='C:\A1\asr\model'
$env:A1_ASR_FFMPEG='C:\A1\bin\ffmpeg.exe'
$env:A1_ASR_TOKEN_FILE='C:\A1\asr\token.txt'
$env:A1_ASR_PORT='18765'
# 可选：A1_ASR_TEMP_DIR；默认系统临时目录
C:\A1\asr-venv\Scripts\python.exe .\asr_windows\asr_service.py
```

后端进程同时设置：

```powershell
$env:A1_ASR_URL='http://127.0.0.1:18765'
$env:A1_ASR_TOKEN_FILE='C:\A1\asr\token.txt'
```

两项均不设置时保留原 Unix socket 模式。TCP 仅允许 IPv4 loopback。
后端每次建立客户端时重读令牌；服务端更换令牌需要重启。
音频文件的 Windows 权限兼容不在本次范围。

```powershell
C:\A1\asr-venv\Scripts\python.exe .\asr_windows\stress.py --port 18765 --token-file C:\A1\asr\token.txt --audio C:\A1\asr\sample.wav --content-type audio/wav --count 20 --interval 0 --out stress.jsonl
```

压测输出只含状态、长度、metrics 和耗时，不含令牌、音频路径或文本。
