"""analyze_product_image 离线回归测试：不调用真实付费模型。

覆盖模型响应解析鲁棒性与严格 fail-closed：
- 纯 JSON / markdown 代码块 / JSON 前后解释文字 / content 数组 / 字段值含花括号
- 首次坏 JSON 后第二次成功（一次格式纠正重试，temperature=0）
- 两次均坏 JSON → 失败
- 缺少必要字段 → 一次重试；两次均缺 → 失败
- 响应缺正文 → 立即失败（不重试）
- 低置信度 / 占位名称 / 非法 entity_mode → 严格失败（不凭猜测成功）
- response_format 不被网关支持时自动去掉重发
- 网络/API 错误安全失败且不泄露密钥/原始响应/data URL
"""
import os
import sys
import types
import shutil
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    sys.modules["requests"] = types.SimpleNamespace(post=None, get=None)

import modules.providers as _pv

_GOOD = '{"target_name":"虎眼石手串","category":"珠宝","entity_mode":"product_object","visual_traits":"棕黄褐色带猫眼光泽","confidence":0.85}'


def _make_product_image(tmpdir, name="product.png"):
    from PIL import Image
    path = os.path.join(tmpdir, name)
    Image.new("RGB", (64, 64), (200, 180, 120)).save(path, "PNG")
    return path


class _MockResp:
    def __init__(self, status_code=200, data=None, headers=None):
        self.status_code = status_code
        self._data = data if data is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"{self.status_code} Client Error")


def _resp_with_content(content, status_code=200):
    return _MockResp(status_code, {"choices": [{"message": {"content": content}}]})


def _resp_with_content_array(parts, status_code=200):
    return _MockResp(status_code, {"choices": [{"message": {"content": parts}}]})


class _PostSequence:
    """按顺序返回预设响应的 requests.post 替身，记录每次调用的 payload。

    队列中的 Exception 实例会被抛出（用于模拟网络/超时异常），仍计入 calls。
    """

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(kwargs)
        if not self._responses:
            raise RuntimeError("no more mock responses queued")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class AnalyzeProductImageOfflineTests(unittest.TestCase):
    def _run_with_mock(self, responses, expect_calls=None):
        """用 mock requests.post 运行 analyze_product_image，返回 (result, post_mock)。

        退避睡眠被 patch 为记录器（不发生真实 sleep），post_mock.sleeps 记录每次
        重试间退避的秒数，供断言“sleep 次数”使用。
        """
        tmpdir = tempfile.mkdtemp(prefix="test_analyze_img_")
        try:
            img = _make_product_image(tmpdir)
            orig_post = _pv.requests.post
            orig_key = _pv._origin_api_key
            orig_sleep = _pv._retry_backoff_sleep
            _pv._origin_api_key = lambda: "fake_key_secret"
            post_mock = _PostSequence(responses)
            post_mock.sleeps = []
            _pv.requests.post = post_mock
            _pv._retry_backoff_sleep = lambda s: post_mock.sleeps.append(s)
            try:
                result = _pv.analyze_product_image(img)
            finally:
                _pv.requests.post = orig_post
                _pv._origin_api_key = orig_key
                _pv._retry_backoff_sleep = orig_sleep
            if expect_calls is not None:
                self.assertEqual(len(post_mock.calls), expect_calls,
                                 f"expected {expect_calls} post calls, got {len(post_mock.calls)}")
            return result, post_mock
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # ---- 解析鲁棒性：各种返回形态均应成功 ----

    def test_pure_json_string(self):
        result, mock = self._run_with_mock([_resp_with_content(_GOOD)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(result["entity_mode"], "product_object")
        self.assertAlmostEqual(result["confidence"], 0.85)
        self.assertIn("response_format", mock.calls[0]["json"])

    def test_markdown_code_block_json(self):
        content = "```json\n" + _GOOD + "\n```"
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")

    def test_text_before_and_after_json(self):
        content = "好的，以下是该产品的分析 JSON：\n" + _GOOD + "\n希望对你有帮助，如需调整请告知。"
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")

    def test_preamble_plus_codeblock(self):
        # 复现真实失败形态：模型在代码块前加了解释文字
        content = "好的，以下是分析 JSON：\n```json\n" + _GOOD + "\n```\n如上。"
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")

    def test_content_array_gemini_style(self):
        parts = [{"type": "text", "text": _GOOD}]
        result, _ = self._run_with_mock([_resp_with_content_array(parts)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")

    def test_content_array_multi_parts(self):
        parts = [{"type": "text", "text": "分析结果："},
                 {"type": "text", "text": _GOOD}]
        result, _ = self._run_with_mock([_resp_with_content_array(parts)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")

    def test_braces_inside_string_value(self):
        # 字段值含花括号：平衡扫描不得在字符串内的 } 处截断
        content = ('{"target_name":"手串","category":"珠宝","entity_mode":"product_object",'
                   '"visual_traits":"纹理{呈}{环}状带{猫眼}","confidence":0.8}')
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "手串")
        self.assertEqual(result["visual_traits"], "纹理{呈}{环}状带{猫眼}")

    def test_nested_object_with_braces_in_strings(self):
        content = ('前缀说明 {"target_name":"手串","category":"珠宝","entity_mode":"product_object",'
                   '"visual_traits":"a}b{c","confidence":0.7,"extra":{"k":"v}w"}} 结尾说明')
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "手串")
        self.assertEqual(result["visual_traits"], "a}b{c")

    # ---- 有限重试：首次坏 JSON 后第二次成功 ----

    def test_retry_after_bad_json_then_success(self):
        bad = _resp_with_content("抱歉，我无法确定图中产品，请提供更多信息。")
        good = _resp_with_content(_GOOD)
        result, mock = self._run_with_mock([bad, good], expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        # 重试应为格式纠正提示、temperature=0
        self.assertEqual(mock.calls[0]["json"]["temperature"], 0.2)
        self.assertEqual(mock.calls[1]["json"]["temperature"], 0.0)
        self.assertIn("response_format", mock.calls[1]["json"])

    def test_both_bad_json_fails(self):
        bad1 = _resp_with_content("这是纯文字解释，没有 JSON。")
        bad2 = _resp_with_content("again no json here at all")
        result, _ = self._run_with_mock([bad1, bad2], expect_calls=2)
        self.assertEqual(result["status"], "error")
        self.assertIn("JSON", result["message"])

    # ---- 缺少必要字段：一次重试 ----

    def test_missing_field_triggers_retry_then_success(self):
        missing = _resp_with_content('{"target_name":"手串","entity_mode":"product_object","confidence":0.8}')
        good = _resp_with_content(_GOOD)
        result, mock = self._run_with_mock([missing, good], expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(mock.calls[1]["json"]["temperature"], 0.0)

    def test_missing_field_both_fail(self):
        missing = _resp_with_content('{"target_name":"手串","entity_mode":"product_object","confidence":0.8}')
        missing2 = _resp_with_content('{"target_name":"手串","entity_mode":"product_object"}')
        result, _ = self._run_with_mock([missing, missing2], expect_calls=2)
        self.assertEqual(result["status"], "error")
        self.assertIn("缺少必要字段", result["message"])

    # ---- 响应缺正文：立即失败，不重试 ----

    def test_empty_content_fails_immediately_no_retry(self):
        result, mock = self._run_with_mock([_resp_with_content("")], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("正文", result["message"])

    def test_content_array_empty_fails(self):
        result, _ = self._run_with_mock([_resp_with_content_array([])], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("正文", result["message"])

    # ---- 严格 fail-closed：值问题不重试、不凭猜测成功 ----

    def test_low_confidence_still_fails_no_retry(self):
        content = '{"target_name":"手串","category":"珠宝","entity_mode":"product_object","visual_traits":"棕色","confidence":0.3}'
        result, mock = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("置信度", result["message"])

    def test_placeholder_name_still_fails_no_retry(self):
        content = '{"target_name":"目标原料","entity_mode":"ingredient_state","visual_traits":"棕色","confidence":0.8}'
        result, mock = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("占位", result["message"])

    def test_invalid_entity_mode_still_fails_no_retry(self):
        content = '{"target_name":"手串","category":"珠宝","entity_mode":"unknown_mode","visual_traits":"棕色","confidence":0.8}'
        result, mock = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("entity_mode", result["message"])

    def test_empty_visual_traits_fails(self):
        content = '{"target_name":"手串","category":"珠宝","entity_mode":"product_object","visual_traits":"","confidence":0.8}'
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("visual_traits", result["message"])

    def test_confidence_out_of_range_fails(self):
        content = '{"target_name":"手串","category":"珠宝","entity_mode":"product_object","visual_traits":"棕色","confidence":1.5}'
        result, _ = self._run_with_mock([_resp_with_content(content)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertIn("confidence", result["message"])

    def test_retry_does_not_save_bad_value(self):
        # 首次坏 JSON，重试返回低置信度 → 仍失败，不得因重试而成功
        bad = _resp_with_content("no json")
        low = _resp_with_content('{"target_name":"手串","entity_mode":"product_object","visual_traits":"棕色","confidence":0.2}')
        result, _ = self._run_with_mock([bad, low], expect_calls=2)
        self.assertEqual(result["status"], "error")
        self.assertIn("置信度", result["message"])

    # ---- response_format 兼容不支持该参数的网关 ----

    def test_response_format_unsupported_then_success_without_it(self):
        class _Conditional:
            def __init__(self):
                self.calls = 0

            def __call__(self, *args, **kwargs):
                self.calls += 1
                payload = kwargs.get("json", {})
                if "response_format" in payload:
                    return _MockResp(400, {"error": {"message": "response_format unsupported"}})
                return _resp_with_content(_GOOD)

        tmpdir = tempfile.mkdtemp(prefix="test_analyze_rf_")
        try:
            img = _make_product_image(tmpdir)
            orig_post = _pv.requests.post
            orig_key = _pv._origin_api_key
            _pv._origin_api_key = lambda: "fake_key_secret"
            cond = _Conditional()
            _pv.requests.post = cond
            try:
                result = _pv.analyze_product_image(img)
            finally:
                _pv.requests.post = orig_post
                _pv._origin_api_key = orig_key
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["target_name"], "虎眼石手串")
            self.assertEqual(cond.calls, 2)  # 一次带参数被拒，一次去掉后成功
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # ---- 网络/API 错误安全失败且不泄露密钥/原始响应 ----

    def test_network_error_safe_fail_no_key_leak(self):
        class _Boom:
            def __call__(self, *args, **kwargs):
                raise Exception("connection reset, token=fake_key_secret")

        tmpdir = tempfile.mkdtemp(prefix="test_analyze_net_")
        try:
            img = _make_product_image(tmpdir)
            orig_post = _pv.requests.post
            orig_key = _pv._origin_api_key
            _pv._origin_api_key = lambda: "fake_key_secret"
            _pv.requests.post = _Boom()
            try:
                result = _pv.analyze_product_image(img)
            finally:
                _pv.requests.post = orig_post
                _pv._origin_api_key = orig_key
            self.assertEqual(result["status"], "error")
            self.assertNotIn("fake_key_secret", result["message"])
            # 不得返回原始响应或 data URL
            self.assertNotIn("data:image", result["message"])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_http_500_safe_fail(self):
        # 连续 5xx：有界重试耗尽后安全失败；保留“500 → 安全失败”语义，
        # 机制更新为 4 次总尝试 + 3 次退避，且错误含 attempts/最后状态。
        result, mock = self._run_with_mock(
            [_MockResp(500, {"error": "server error"})] * 4, expect_calls=4)
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(mock.sleeps), 3)  # 4 次尝试间 3 次退避
        self.assertIn("attempts", result["message"])
        self.assertIn("500", result["message"])

    # ---- 瞬时故障有界重试（共用请求路径）----

    def test_503_then_200_success(self):
        """503 后重试一次即 200 成功：断言请求 2 次、退避 1 次。"""
        result, mock = self._run_with_mock(
            [_MockResp(503), _resp_with_content(_GOOD)], expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(len(mock.sleeps), 1)

    def test_429_then_200_success(self):
        """429 后重试一次即 200 成功：断言请求 2 次、退避 1 次。"""
        result, mock = self._run_with_mock(
            [_MockResp(429), _resp_with_content(_GOOD)], expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(len(mock.sleeps), 1)

    def test_401_not_retried_immediate_fail(self):
        """401 不可重试：立即失败，断言请求 1 次、退避 0 次。"""
        result, mock = self._run_with_mock([_MockResp(401)], expect_calls=1)
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(mock.sleeps), 0)
        self.assertIn("401", result["message"])

    def test_consecutive_503_exhausted_fail(self):
        """连续 503 耗尽：4 次尝试后失败，断言请求 4 次、退避 3 次，错误含 attempts/503。"""
        result, mock = self._run_with_mock(
            [_MockResp(503)] * 4, expect_calls=4)
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(mock.sleeps), 3)
        self.assertIn("attempts", result["message"])
        self.assertIn("503", result["message"])

    def test_timeout_then_success(self):
        """读取超时后重试一次即 200 成功：断言请求 2 次、退避 1 次。"""
        result, mock = self._run_with_mock(
            [requests.exceptions.Timeout("read timed out"), _resp_with_content(_GOOD)],
            expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(len(mock.sleeps), 1)

    def test_connection_error_then_success(self):
        """网络连接错误后重试一次即 200 成功：断言请求 2 次、退避 1 次。"""
        result, mock = self._run_with_mock(
            [requests.exceptions.ConnectionError("connection reset by peer"),
             _resp_with_content(_GOOD)],
            expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["target_name"], "虎眼石手串")
        self.assertEqual(len(mock.sleeps), 1)

    def test_backoff_increasing_1_2(self):
        """两次 503 后第三次 200 成功：指数退避应为 1s、2s。"""
        result, mock = self._run_with_mock(
            [_MockResp(503), _MockResp(503), _resp_with_content(_GOOD)], expect_calls=3)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(mock.sleeps, [1.0, 2.0])

    def test_retry_after_header_respected(self):
        """429 带数值 Retry-After=5：退避取 max(指数1, 5)=5s。"""
        result, mock = self._run_with_mock(
            [_MockResp(429, headers={"Retry-After": "5"}), _resp_with_content(_GOOD)],
            expect_calls=2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(mock.sleeps, [5.0])

    def test_retry_after_capped_at_8s(self):
        """Retry-After=60 超过上限：每次退避被截断为 8s（不无限服从服务器）。"""
        result, mock = self._run_with_mock(
            [_MockResp(429, headers={"Retry-After": "60"}),
             _MockResp(429, headers={"Retry-After": "60"}),
             _resp_with_content(_GOOD)],
            expect_calls=3)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(mock.sleeps, [8.0, 8.0])

    def test_exhaustion_message_has_attempts_and_last_exception(self):
        """超时耗尽：错误含 attempts 与最后异常类型，不只返回模糊失败。"""
        result, mock = self._run_with_mock(
            [requests.exceptions.Timeout("read timed out")] * 4, expect_calls=4)
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(mock.sleeps), 3)
        self.assertIn("attempts", result["message"])
        self.assertIn("Timeout", result["message"])

    def test_invalid_envelope_safe_fail(self):
        class _BadJsonResp(_MockResp):
            def json(self):
                raise ValueError("not json")
        result, _ = self._run_with_mock([_BadJsonResp(200)], expect_calls=1)
        self.assertEqual(result["status"], "error")

    def test_no_key_fails(self):
        tmpdir = tempfile.mkdtemp(prefix="test_analyze_nokey_")
        try:
            img = _make_product_image(tmpdir)
            orig_key = _pv._origin_api_key
            _pv._origin_api_key = lambda: ""
            try:
                result = _pv.analyze_product_image(img)
            finally:
                _pv._origin_api_key = orig_key
            self.assertEqual(result["status"], "error")
            self.assertIn("密钥", result["message"])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_missing_image_path_fails(self):
        result = _pv.analyze_product_image("/nonexistent/path/x.png")
        self.assertEqual(result["status"], "error")

    def test_error_message_never_contains_raw_response(self):
        # 两次坏 JSON 的错误消息不得回显模型原始正文
        bad1 = _resp_with_content("SECRET_RAW_PAYLOAD_MARKER_123")
        bad2 = _resp_with_content("another_SECRET_RAW_PAYLOAD_MARKER_456")
        result, _ = self._run_with_mock([bad1, bad2], expect_calls=2)
        self.assertEqual(result["status"], "error")
        self.assertNotIn("SECRET_RAW_PAYLOAD_MARKER", result["message"])


if __name__ == "__main__":
    unittest.main()
