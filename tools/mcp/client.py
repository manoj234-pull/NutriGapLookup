"""Bounded local stdio client for the project's pinned MCP subset."""
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading

class NutritionMCP:

    def __enter__(self):
        self.process = subprocess.Popen([sys.executable, '-m', 'tools.mcp.server'], cwd=Path(__file__).resolve().parents[2], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.messages = queue.Queue()
        self.counter = 0
        threading.Thread(target=self._read, daemon=True).start()
        try:
            result = self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'nutrition-app', 'version': '0.1.0'}})
            if result['protocolVersion'] != '2025-06-18':
                raise RuntimeError('Unsupported protocol version')
            self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) + '\n')
            self.process.stdin.flush()
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def _read(self):
        for line in self.process.stdout:
            self.messages.put(line)
        self.messages.put(None)

    def request(self, method, params):
        self.counter += 1
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': self.counter, 'method': method, 'params': params}, allow_nan=False) + '\n')
        self.process.stdin.flush()
        try:
            line = self.messages.get(timeout=20)
        except queue.Empty:
            raise TimeoutError('Local MCP tool timed out') from None
        if line is None:
            raise RuntimeError('Local MCP server exited')
        response = json.loads(line)
        if response.get('id') != self.counter or 'error' in response:
            raise RuntimeError('MCP response error: ' + str(response.get('error', 'request ID mismatch')))
        return response['result']

    def list_tools(self):
        return self.request('tools/list', {})['tools']

    def call(self, name, arguments):
        result = self.request('tools/call', {'name': name, 'arguments': arguments})
        if result.get('isError'):
            raise ValueError(result['content'][0]['text'])
        return json.loads(result['content'][0]['text'])

    def __exit__(self, *args):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()
