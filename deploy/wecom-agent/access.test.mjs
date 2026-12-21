import assert from "node:assert/strict";
import test from "node:test";
import { taskRoute } from "./access.mjs";

test("accepts every WeCom sender in private conversations and groups", () => {
  const group = { chattype: "group", chatid: "group-a", from: { userid: "new-member" } };
  assert.deepEqual(taskRoute(group), {
    chat: "group-a", memberKey: JSON.stringify(["member", "new-member"]),
    privateKey: JSON.stringify(["single", "new-member", "new-member"]), key: JSON.stringify(["group", "group-a", "new-member"]), privateChat: false,
  });
  assert.equal(taskRoute({ ...group, chatid: undefined }), undefined);
  assert.equal(taskRoute({ ...group, from: {} }), undefined);
  const privateChat = { chattype: "single", from: { userid: "new-member" } };
  assert.equal(taskRoute(privateChat).privateChat, true);
});

test("task results have distinct requester and conversation keys", () => {
  const group = { chattype: "group", chatid: "group-a", from: { userid: "one" } };
  const route = taskRoute(group);
  assert.notEqual(route.key, taskRoute({ ...group, from: { userid: "two" } }).key);
  assert.notEqual(route.key, taskRoute({ ...group, chatid: "group-b" }).key);
});

test("members reuse one context across private chats and groups", () => {
  const body = { chattype: "single", from: { userid: "one" } };
  const direct = taskRoute(body);
  const group = taskRoute({ ...body, chattype: "group", chatid: "group-a" });
  assert.equal(direct.memberKey, group.memberKey);
  assert.equal(direct.key, group.privateKey);
  assert.notEqual(direct.memberKey, taskRoute({ ...body, from: { userid: "two" } }).memberKey);
});
