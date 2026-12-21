export function taskRoute(body) {
  const user = body?.from?.userid;
  if (typeof user !== "string" || !user) return undefined;
  const privateChat = body.chattype === "single";
  const chat = privateChat ? user : body.chattype === "group" && body.chatid;
  if (typeof chat !== "string" || !chat) return undefined;
  return { chat, memberKey: JSON.stringify(["member", user]), privateKey: JSON.stringify(["single", user, user]), key: JSON.stringify([body.chattype, chat, user]), privateChat };
}
