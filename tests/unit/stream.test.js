// Streamed print jobs: the chunking, the retry when the hub has no room, and
// the all-black flag the hub's head protection relies on (web/stream.js).
import { test } from "node:test";
import assert from "node:assert/strict";
import { allBlack, streamJob, toBase64 } from "../../web/stream.js";

const bytes = (n, f = (i) => (i * 37 + 11) & 0xff) => Uint8Array.from({ length: n }, (_, i) => f(i));
const fromB64 = (s) => Uint8Array.from(Buffer.from(s, "base64"));

/** A hub that takes each chunk, except every `busyEvery`-th one (no room: taken 0). */
function hub(total, { room = 2048, busyEvery = 0 } = {}) {
    const got = [];
    const calls = [];
    let n = 0;
    return {
        got: () => Uint8Array.from(got),
        calls,
        data: async (p) => {
            calls.push(p);
            assert.ok(p.off <= got.length, "never a gap");
            const b = fromB64(p.b64);
            if (p.off + b.length <= got.length) {
                return { taken: 0, next: got.length, room };
            }
            n++;
            if (busyEvery && n % busyEvery === 0) {
                return { taken: 0, next: got.length, room: 0 };
            }
            got.push(...b.subarray(got.length - p.off));
            assert.ok(got.length <= total);
            return { taken: b.length, next: got.length, room };
        },
    };
}

test("the bitmap arrives whole, in chunks of at most `chunk` bytes", async () => {
    const src = bytes(104 * 1218);
    const h = hub(src.length);
    const sent = [];
    await streamJob(7, src, 640, { data: h.data, onSent: (n) => sent.push(n), wait: async () => {} });
    assert.deepEqual(h.got(), src);
    assert.ok(h.calls.every((p) => p.job === 7 && fromB64(p.b64).length <= 640));
    assert.equal(h.calls.length, Math.ceil(src.length / 640));
    assert.equal(sent.at(-1), src.length);
    // a chunk is 856 base64 chars: the op stays under the parent's ~960 B params
    assert.ok(JSON.stringify(h.calls[0]).length < 960);
});

test("no room: the same chunk goes again after a wait, and nothing is lost or doubled", async () => {
    const src = bytes(5000);
    const h = hub(src.length, { busyEvery: 3 });
    let waits = 0;
    await streamJob(1, src, 640, { data: h.data, wait: async () => { waits++; } });
    assert.deepEqual(h.got(), src);
    assert.ok(waits >= 3);
});

test("a resend the hub already has moves on to its next offset", async () => {
    const src = bytes(1500);
    const seen = new Set();
    const data = async (p) => {
        if (!seen.has(p.off)) {
            seen.add(p.off);
            return { taken: 0, next: Math.min(p.off + 640, src.length), room: 2048 };   // took it before the reply was lost
        }
        throw new Error("sent twice");
    };
    await streamJob(1, src, 640, { data, wait: async () => {} });
    assert.deepEqual([...seen], [0, 640, 1280]);
});

test("cancel stops the stream before the next chunk", async () => {
    const src = bytes(5000);
    const h = hub(src.length);
    let stop = false;
    await assert.rejects(
        streamJob(1, src, 640, { data: async (p) => { const r = await h.data(p); stop = h.calls.length === 2; return r; },
            stop: () => stop, wait: async () => {} }),
        (e) => e.cancelled === true,
    );
    assert.equal(h.calls.length, 2);
});

test("a hub error ends the stream with that error", async () => {
    const src = bytes(2000);
    const data = async () => { throw Object.assign(new Error("no such streamed job"), { code: "no such job" }); };
    await assert.rejects(streamJob(1, src, 640, { data, wait: async () => {} }), /no such streamed job/);
});

test("allBlack follows the model's black bit", () => {
    assert.equal(allBlack(new Uint8Array(96).fill(0x00), 0), true);    // PM220, P21: 0 burns
    assert.equal(allBlack(new Uint8Array(96).fill(0xff), 1), true);    // D30: 1 burns
    assert.equal(allBlack(new Uint8Array(96).fill(0xff), 0), false);
    const b = new Uint8Array(96);
    b[95] = 1;
    assert.equal(allBlack(b, 0), false);
});

test("toBase64 is standard base64", () => {
    const b = bytes(1000, (i) => i & 0xff);
    assert.equal(toBase64(b), Buffer.from(b).toString("base64"));
    assert.equal(toBase64(new Uint8Array(0)), "");
});
