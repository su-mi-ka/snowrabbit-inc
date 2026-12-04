"""A confirmed attachment send must deliver the selected bytes, including with an empty caption."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

from tests.test_outside_seats import OutsideBase
from tests.test_seat_rules import ARIA, SAKURA


class AttachmentDeliveryTests(OutsideBase):
    def upload(self, name, content):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/attachments", body=content, headers={
                "Content-Type": "application/octet-stream", "X-Attachment-Name": quote(name, safe="")
            })
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_same_binary_reaches_native_transport_and_shared_inbox(self):
        original = bytes(range(256)) * 4097  # Larger than the board's text-request limit.
        name = "図面 02.bin"
        status, result = self.upload(name, original)
        self.assertIn(status, (200, 201))
        uploaded = result["attachment"]
        self.assertEqual((uploaded["name"], uploaded["size"]), (name, len(original)))
        status, sent = self.request("POST", "/api/agents/broadcast", {
            "confirm": True, "prompt": "", "agentIds": [ARIA, SAKURA], "attachmentIds": [uploaded["id"]]
        })
        self.assertEqual((status, sent["sent"], sent["failed"]), (200, 2, 0))
        self.assertEqual(len(self.cli.sent), 1)
        recipient, args = self.cli.sent[0]
        self.assertEqual(recipient, ARIA)
        delivered = Path(args["attachments"][0]["path"])
        self.assertEqual(delivered.name, name)
        self.assertEqual(delivered.read_bytes(), original)
        self.assertIn(str(delivered), self.inbox.read_text(encoding="utf-8"))

    def test_a_missing_attachment_does_not_send_the_text_alone(self):
        status, _ = self.request("POST", f"/api/agents/{ARIA}/send", {
            "confirm": True, "prompt": "See the file", "attachmentIds": ["0" * 32]
        })
        self.assertEqual(status, 400)
        self.assertEqual(self.cli.sent, [])

    def test_picker_name_cannot_choose_a_directory(self):
        status, _ = self.upload("../test.bin", b"content")
        self.assertEqual(status, 400)


class NativeReceiptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_operator_attachment_does_not_inherit_the_service_launchers_agent_id(self):
        helper = Path(__file__).resolve().parents[1] / "paseo_mobile" / "send_attachments.mjs"
        js = """
          import assert from 'node:assert/strict';
          const {sendUploadedFiles} = await import(process.argv[1]);
          const descriptor = {id:'sample',fileName:'proof.bin',size:3,type:'uploaded_file'};
          const client = {
            async uploadFile(input) {
              assert.deepEqual([...input.bytes],[0,37,255]);
              return {file:descriptor};
            },
            async sendAgentMessage(id,text,opts) {
              assert.equal(opts.sourceAgentId,undefined);
              assert.equal(opts.activeTurnBehavior,'steer');
              assert.equal(opts.attachments[0],descriptor);
              return {deliveryStatus:'queued'};
            }
          };
          const result=await sendUploadedFiles(client,{agentId:'receiver',text:'read',behavior:'steer',
            attachments:[{path:process.argv[2],name:'proof.bin',size:3,mimeType:'application/octet-stream'}]});
          assert.equal(result.status,'queued');
        """
        with tempfile.TemporaryDirectory() as directory:
            proof = Path(directory) / "proof.bin"
            proof.write_bytes(bytes([0, 37, 255]))
            subprocess.run([shutil.which("node"), "--input-type=module", "-e", js, helper.as_uri(), str(proof)],
                           check=True, capture_output=True, timeout=15,
                           env={**os.environ, "PASEO_AGENT_ID": "service-launcher"})
