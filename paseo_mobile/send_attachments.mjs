// Use the runtime shipped with the configured Paseo CLI, including its host and credential lookup.
import {readFile, realpath} from "node:fs/promises";
import {createRequire} from "node:module";
import {dirname, join, resolve} from "node:path";
import {pathToFileURL} from "node:url";

async function cliDirectory(binary) {
  const actual = await realpath(binary);
  const candidates = new Set();
  for (const file of [actual, resolve(binary)]) {
    const directory = dirname(file);
    try {
      candidates.add(dirname(createRequire(pathToFileURL(file)).resolve("@getpaseo/cli/package.json")));
    } catch { /* npm also installs the executable inside the package or beside node_modules. */ }
    candidates.add(resolve(directory, ".."));
    candidates.add(join(directory, "node_modules", "@getpaseo", "cli"));
    candidates.add(resolve(directory, "..", "lib", "node_modules", "@getpaseo", "cli"));
  }
  for (const directory of candidates) {
    try {
      const pkg = JSON.parse(await readFile(join(directory, "package.json"), "utf8"));
      if (pkg.name === "@getpaseo/cli") return directory;
    } catch { /* Try the next layout. */ }
  }
  throw new Error("The configured Paseo installation does not provide file uploads.");
}

export async function sendUploadedFiles(client, request) {
  const attachments = [];
  for (const part of request.attachments) {
    const bytes = await readFile(part.path);
    if (bytes.length !== part.size) throw new Error("Attachment size changed before delivery.");
    const reply = await client.uploadFile({fileName: part.name, mimeType: part.mimeType, bytes});
    if (reply.error || !reply.file || reply.file.size !== bytes.length) {
      throw new Error(reply.error || "The receiving host did not confirm the attachment.");
    }
    attachments.push(reply.file);
  }
  const receipt = await client.sendAgentMessage(request.agentId, request.text, {
    // The board's authenticated operator sent this message. The agent that launched
    // the board service, if any, is not the sender.
    attachments, activeTurnBehavior: request.behavior
  });
  if (request.wait) {
    const finished = await client.waitForFinish(request.agentId, 600000);
    return {agentId: request.agentId, status: finished.status, attachmentCount: attachments.length};
  }
  return {agentId: request.agentId, status: receipt.deliveryStatus || "sent", attachmentCount: attachments.length};
}

async function main() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const request = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  const directory = await cliDirectory(request.binary);
  const {selectDaemonTarget} = await import(pathToFileURL(join(directory, "dist/utils/daemon-target.js")));
  const {connectToDaemon} = await import(pathToFileURL(join(directory, "dist/utils/client.js")));
  const client = await connectToDaemon({target: selectDaemonTarget(request.host ? {host: request.host} : {})});
  try {
    const receipt = await sendUploadedFiles(client, request);
    process.stdout.write(JSON.stringify(receipt));
  } finally {
    await client.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main().catch(error => {
    process.stderr.write(String(error?.message || "Paseo file delivery failed"));
    process.exitCode = 1;
  });
}
