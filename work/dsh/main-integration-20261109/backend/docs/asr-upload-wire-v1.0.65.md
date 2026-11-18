# 固定 v1.0.65 +upload 返回契约与私有取证

本修复仅针对固定二进制/hash的`minutes +upload`，不能把其他minutes命令的统一信封泛化到上传。

`internal/shortcut/minutes/alignment.go`的upload声明未设置OutputRollout；`executeMinutesUpload`把`performMinutesUpload`产生的map直接交给`rt.Output`。`internal/output/rollout.go`未声明默认legacy_only；`internal/shortcut/runner.go`非Unified路径走`WriteCommandPayload`，`internal/output/formatter.go`直接写业务JSON。`withMinutesUploadResult`声明结果Schema，不会把runtime自动迁移为统一信封。固定tag原文件/行号/URL/SHA见本轮agent11/evidence-delta证据。

成功业务map顶层字段：operation=`minutes.upload`、complete=true、sessionId、taskUuid、sizeBytes、uploadAttempts、completeAttempts、verified=true。不是`{ok,outcome,data}`。`asr_result.upload_payload`只接此顶层结构、拒绝未证实封套/显式失败/递归包装；宿主继续校验实际音频大小、ID格式、完成/verified与尝试预算。sessionId不复制到app或公共结果。

此前mock-live响应未经此输出链核对，错误地包了统一success信封，故原30项不能称真实upload wire覆盖。监督新真实job返回exit0但首验ASR_UPLOAD_UNVERIFIED、无checkpoint；当时没有保留stdout，静态根因能确定解析器错配，不能复原该次具体返回或补填UUID。两个真实unknown都保留，不重传、不搜索猜ID。

ASRHost在调用前，先在host-config父目录`command-results/<attempt>-<kind>/`创建0700目录和0600 stdout.bin/stderr.bin/meta.json；保留失败会在Popen前拒绝。Host.run返回、非零判断或JSON解码前落盘原始字节；中断/超时finally保存有界部分，complete_output=false。上限stdout1MiB、stderr64KiB；meta记录job/attempt/instance/generation/audioSHA、退出码、截断、字节数与SHA。complete_output仅表示输出采集完成，不表示上传/ASR成功。结束落盘失败不继续成功或后续读取。

原始文件可能含session、签名链接或逐字稿，只留监督私有目录。它们不进入应用state/SQLite、公共job、前端、源包或普通日志；开发不得读取真实私有内容。公开结果仍只有固定错误/最小来源链。只有监督在准确授权下检查私有资料并核绑定，才可能决定后续有界恢复，不能从捕获文件自动重新执行操作。

CLI内部basic失败而不返回UUID、命令非零、格式未知或校验失败仍保守unknown。已知响应UUID仍在下一步前checkpoint；撤权/取消后可保存已发操作的取证，但不得据旧快照继续读取、导入或恢复授权。其他命令保持既有精确parser，未扩大命令白名单或真实操作权限。
