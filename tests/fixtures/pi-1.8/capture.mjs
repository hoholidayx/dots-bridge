// From this directory: node capture.mjs /path/to/@earendil-works/pi-coding-agent > chat.json
// Development only. Pytest consumes the recorded request bodies without Pi or Node.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {Socket} from "node:net";
import {resolve} from "node:path";
import {pathToFileURL} from "node:url";

const root = resolve(process.argv[2]);
assert.equal(JSON.parse(readFileSync(resolve(root, "package.json"))).version, "1.8.0");
const load = name => import(pathToFileURL(resolve(root, "dist/core/compaction", name)));
const requests = [];
Socket.prototype.connect = () => { throw new Error("network disabled"); };
globalThis.fetch = async (input, init) => {
  const request = new Request(input, init);
  assert.equal(request.url, "https://example.invalid/v1/chat/completions");
  requests.push(await request.json());
  const chunk = {
    id: "fake", object: "chat.completion.chunk", created: 1, model: "dots",
    choices: [{index: 0, delta: {role: "assistant", content: ""}, finish_reason: "stop"}],
  };
  return new Response("data: " + JSON.stringify(chunk) + "\n\ndata: [DONE]\n\n", {
    headers: {"content-type": "text/event-stream"},
  });
};

const {compact, generateSummary} = await load("compaction.js");
const {generateBranchSummary} = await load("branch-summarization.js");
const {createFileOps} = await load("utils.js");
const model = {
  api: "openai-completions", baseUrl: "https://example.invalid/v1", provider: "test",
  id: "dots", name: "dots", input: ["text"], reasoning: false,
  contextWindow: 128000, maxTokens: 4000,
  cost: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0},
};
const user = {role: "user", content: "toy context", timestamp: 1};
for (const previous of [undefined, "previous marker"]) {
  const result = await generateSummary(
    [user], model, 1024, "fake", undefined, undefined, undefined, previous,
  );
  assert.equal(result, "");
}
await compact({
  firstKeptEntryId: "b", tokensBefore: 999, messagesToSummarize: [user],
  turnPrefixMessages: [user], isSplitTurn: true, fileOps: createFileOps(),
}, model, "fake");
const entry = {type: "message", message: user, id: "a", parentId: null, timestamp: new Date(1).toISOString()};
await generateBranchSummary([entry], {model, apiKey: "fake"});

assert.equal(requests.length, 5);
const [initial, update, history, split, branch] = requests;
assert.deepEqual(history, initial);
console.log(JSON.stringify({initial, update, split, branch}, null, 2));
