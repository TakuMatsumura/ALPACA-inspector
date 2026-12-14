// Synthetic events for A22. One failure is intentional.
import test from "node:test";
import assert from "node:assert/strict";

test("reserve", () => assert.equal(new Set(["room", "room"]).size, 1));
test("cancel", () => assert.ok(new Set(["room"]).delete("other")));
test.todo("retry");
