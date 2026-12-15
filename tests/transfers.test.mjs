import assert from "node:assert/strict";
import { setImmediate as tick } from "node:timers/promises";
import test from "node:test";

import { Transfers } from "../web/transfers.js";

const destination = { root: "models", path: "TTS/Example" };
const file = new File(["abc"], "model.bin");

test("the instance takes over a background upload across sidebar mounts", async t => {
  const upload = Promise.withResolvers();
  const firstList = Promise.withResolvers();
  let remote;
  let signal;
  let first = true;
  const client = new Transfers((url, options) => {
    if (options.body) {
      assert.equal(options.body, file);
      signal = options.signal;
      const query = new URL(url, "http://localhost").searchParams;
      assert.match(query.get("id"), /^[0-9a-f]{32}$/);
      assert.equal(query.get("kind"), "upload");
      remote = { id: query.get("id"), status: "running", received: 2 };
      return upload.promise;
    }
    assert.equal(url, "/transfers");
    if (first) {
      first = false;
      return firstList.promise;
    }
    return Promise.resolve({ tasks: [remote] });
  });

  let tasks;
  const mount = () => client.watch(list => { tasks = list; }, assert.fail);
  client.upload(destination, file);
  const dispose = mount();
  assert.equal(tasks[0].name, "model.bin");
  dispose();
  assert.equal(signal.aborted, false);
  t.after(mount());
  await tick();
  firstList.resolve({ tasks: [] });
  await tick();
  assert.deepEqual(tasks, [remote]);
  remote = { ...remote, status: "completed" };
  upload.resolve({ task: remote });
  await tick();
  assert.deepEqual(tasks, [remote]);
});

test("an upload can be cancelled before the instance lists it", async t => {
  const client = new Transfers(async (url, options) => {
    if (!options.body) return { tasks: [] };
    return new Promise((resolve, reject) => options.signal.addEventListener("abort", () => reject(new Error("aborted"))));
  }, assert.fail);
  let tasks;
  client.upload(destination, file);
  t.after(client.watch(list => { tasks = list; }, assert.fail));
  await client.change(tasks[0], "stop");
  await tick();
  assert.equal(tasks[0].status, "stopped");
  assert.deepEqual(tasks[0].actions, ["discard"]);
  await client.change(tasks[0], "discard");
  assert.deepEqual(tasks, []);
});

test("a rejected upload remains visible even without a server record", async t => {
  const client = new Transfers(async (url, options) => {
    if (options.body) throw new Error("Folder busy");
    return { tasks: [] };
  }, assert.fail);
  client.upload(destination, file);
  await tick();
  let tasks;
  t.after(client.watch(list => { tasks = list; }, assert.fail));
  await tick();
  assert.equal(tasks[0].status, "failed");
  assert.equal(tasks[0].error, "Folder busy");
  assert.deepEqual(tasks[0].actions, ["discard"]);
});

test("connection loss shows the failed upload instead of its last progress", async t => {
  const upload = Promise.withResolvers();
  let id, tasks, disconnected;
  const client = new Transfers(async (url, options) => {
    if (options.body) {
      id = new URL(url, "http://localhost").searchParams.get("id");
      return upload.promise;
    }
    if (disconnected) throw new Error("Offline");
    return { tasks: [{ id, status: "running", received: 2 }] };
  });
  let error;
  client.upload(destination, file);
  t.after(client.watch(list => { tasks = list; }, err => { error = err; }));
  await tick();
  assert.equal(tasks[0].received, 2);
  disconnected = true;
  upload.reject(new Error("Upload interrupted"));
  await tick();
  assert.equal(error.message, "Offline");
  assert.equal(tasks.length, 1);
  assert.equal(tasks[0].status, "failed");
});

test("starting a download and stopping an install use the shared API", async () => {
  const calls = [];
  const client = new Transfers(assert.fail, async (...args) => {
    calls.push(args);
    return { task: { status: "stopped" } };
  });
  const url = "https://example.org/model.bin";
  await client.download(destination, file.name, url);
  const task = { id: "example", kind: "install" };
  await Promise.all([client.change(task, "stop"), client.change(task, "stop")]);
  assert.deepEqual(calls, [
    ["/transfers", { ...destination, kind: "download", name: file.name, url }],
    ["/transfers/example/stop"],
  ]);
});
