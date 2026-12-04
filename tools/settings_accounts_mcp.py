"""Open configured 8090 service accounts over MCP stdio."""
import argparse
import json
import sys
from http.client import HTTPConnection, HTTPException

from strata_mcp import StdioToolServer, ToolError


class AccountTools:
    def __init__(self, port=8090):
        self.port = port

    def defs(self):
        return [{
            "name": "account_open",
            "description": ("Open a configured service account on the host, e.g. 打开盒马. "
                            "Supply its exact service name or its account ID from Settings. "
                            "Complete sign-in or SMS verification in the opened service."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "description": "Configured service name, e.g. 盒马"},
                    "id": {"type": "string", "description": "Account ID shown in 8090 Settings"},
                },
                "oneOf": [{"required": ["service"]}, {"required": ["id"]}],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": False, "idempotentHint": False},
        }]

    def call(self, name, arguments):
        if name != "account_open":
            raise KeyError(name)
        if not isinstance(arguments, dict) or set(arguments) not in ({"service"}, {"id"}):
            raise ToolError("请提供已配置的服务名 service 或账号 ID id。")
        selector = next(iter(arguments.values()))
        if not isinstance(selector, str) or not selector.strip() or len(selector) > 120:
            raise ToolError("服务名或账号 ID 无效。")
        conn = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request("POST", "/api/accounts/open", body=json.dumps(arguments).encode(),
                         headers={"Content-Type": "application/json", "X-Lum-Account-Client": "stdio"})
            response = conn.getresponse()
            receipt = json.loads(response.read(8192))
            if not isinstance(receipt, dict):
                raise ToolError("账号服务返回的回执无效。")
            if response.status == 400:
                raise ToolError(str((receipt.get("error") or {}).get("message") or "打开账号失败。"))
            if response.status != 200 or receipt.get("ok") is not True:
                raise ToolError("8090 未确认打开账号，请检查账号设置。")
            return {key: receipt[key] for key in ("ok", "id", "service", "mode")}
        except (OSError, HTTPException, ValueError, KeyError) as error:
            raise ToolError("无法确认账号是否打开，请检查本机 8090。") from error
        finally:
            conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings-port", type=int, default=8090)
    args = parser.parse_args()
    StdioToolServer(AccountTools(args.settings_port),
                    {"name": "lum-accounts", "title": "Lum Accounts", "version": "1"},
                    "Call account_open with a configured service name or account ID.", sys.stdout.buffer).serve(sys.stdin.buffer)
