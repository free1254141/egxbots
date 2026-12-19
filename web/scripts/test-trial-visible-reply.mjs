import assert from "node:assert/strict";
import test from "node:test";
import { activeTrialExpiry, canObserveVerifiedReply, hasVerifiedAnswerOutcome, observeReplyInViewport, TRIAL_VISIBLE_REPLY_EVENT } from "../src/lib/trial-visible-reply.ts";

test("only accepts explicit versioned success, not done/fallback/error", () => {
  const success = { type: "done", answer_outcome: "answer", answer_outcome_version: 1 };
  assert.equal(hasVerifiedAnswerOutcome(success), true);
  for (const event of [
    { type: "done" }, { ...success, answer_outcome_version: "1" },
    { ...success, answer_outcome_version: 2 }, { ...success, answer_outcome: "fallback" },
    { ...success, error: "x" }, { ...success, vision_error: true }, { ...success, graceful_fallback: true },
    undefined,
  ]) assert.equal(hasVerifiedAnswerOutcome(event), false);
});

test("only observes current owner, session and fresh reply, not loaded history", () => {
  const reply = { owner: "fixture", sessionId: "another-fixture", messageId: "new", completedAt: 1000 };
  assert.equal(canObserveVerifiedReply(reply, "fixture", "another-fixture", 1001), true);
  assert.equal(canObserveVerifiedReply(reply, "wrong", "another-fixture", 1001), false);
  assert.equal(canObserveVerifiedReply(reply, "fixture", "wrong", 1001), false);
  assert.equal(canObserveVerifiedReply(reply, "fixture", "another-fixture", 601000), false);
  assert.equal(canObserveVerifiedReply(reply, "fixture", "another-fixture", 999), false);
  assert.equal(canObserveVerifiedReply(null, "fixture", "another-fixture", 1001), false);
});

test("only counts an explicitly active trial, not expired or paid access", () => {
  const end = "2026-12-19T18:00:00Z";
  const expiry = Date.parse(end);
  const plan = { is_trial: true, trial_expires_at: end };
  assert.equal(activeTrialExpiry(plan, expiry - 1), expiry);
  assert.equal(activeTrialExpiry(plan, expiry), null);
  assert.equal(activeTrialExpiry({ ...plan, has_paid_subscription: true }, expiry - 1), null);
  assert.equal(activeTrialExpiry({ ...plan, has_paid_before: true }, expiry - 1), null);
  assert.equal(activeTrialExpiry({ ...plan, is_trial: false }, expiry - 1), null);
});

test("sends a fixed event without owner, session, message, or query fields", () => {
  assert.deepEqual(TRIAL_VISIBLE_REPLY_EVENT, {
    event_name: "feature_use", path: "/chat",
    metadata: { feature: "trial_journey", action: "first_reply_visible", version: 1 },
  });
});


test("viewport only reports actual visible intersections and invalidates stale callbacks", () => {
  const target = {};
  const root = {};
  let emit;
  let observationOptions;
  let disconnects = 0;
  let reobserves = 0;
  let listener;
  const doc = {
    visibilityState: "hidden",
    addEventListener(_name, cb) { listener = cb; },
    removeEventListener(_name, cb) { assert.equal(listener, cb); listener = undefined; },
  };
  class MockObserver {
    constructor(callback, options) { emit = callback; observationOptions = options; }
    observe(node) { assert.equal(node, target); reobserves++; }
    unobserve(node) { assert.equal(node, target); }
    disconnect() { disconnects++; }
  }
  const seen = [];
  const dispose = observeReplyInViewport(target, root, visible => seen.push(visible), doc, MockObserver);
  assert.deepEqual(observationOptions, { root, threshold: 0.01 });
  emit([{ target, isIntersecting: true, intersectionRatio: 0.5 }]);
  assert.equal(seen.length, 0);
  doc.visibilityState = "visible";
  listener();
  assert.equal(reobserves, 2);
  emit([{ target, isIntersecting: false, intersectionRatio: 0 }]);
  emit([{ target, isIntersecting: true, intersectionRatio: 0.005 }]);
  assert.equal(seen.length, 0);
  emit([{ target, isIntersecting: true, intersectionRatio: 0.12 }]);
  assert.equal(seen.length, 1);
  assert.equal(seen[0](), true);
  dispose();
  emit([{ target, isIntersecting: true, intersectionRatio: 0.12 }]);
  assert.equal(seen.length, 1);
  assert.equal(seen[0](), false);
  assert.equal(disconnects, 1);
});
