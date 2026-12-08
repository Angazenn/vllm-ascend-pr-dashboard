# vLLM Ascend · @Angazenn PR 看板

基于 [wangxiyuan/vllm-ascend-pr-dashboard](https://github.com/wangxiyuan/vllm-ascend-pr-dashboard) 设计的个人 CODEOWNERS PR 看板，聚焦 `vllm-project/vllm-ascend` 中 `CODEOWNERS` 涉及 `@Angazenn` 的 Open PR，每天 09:00、14:00、19:00（UTC+8）由 GitHub Actions 自动采集并发布到 GitHub Pages。

## 在线地址

<https://angazenn.github.io/vllm-ascend-pr-dashboard/>

## 本地运行

```bash
python3 -m unittest discover -s collector/tests -t . -v
GH_TOKEN=$(gh auth token) python3 -m collector.collect --state .state --out site/data --target-owner Angazenn
python3 -m collector.collect --state .state --out site/data --target-owner Angazenn --offline
python3 -m http.server 8000 --directory site
```

`collector/codeowners.py` 沿用 `vllm-project/vllm-ascend` 合并门禁（Apache-2.0）的路径匹配与 `SKIP(owner)`/`TODO(owner)` 规则。
