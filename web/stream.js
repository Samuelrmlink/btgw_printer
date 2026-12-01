/** Streamed print jobs (printer.print {source:"stream"} + printer.data):
 * the pieces with no board or DOM in them, so the unit tests can run them.
 * print.js does the rest. docs/architecture.md, "Streamed jobs". */

const STREAM_RETRY_MS = 40;

/** True when every byte burns: the hub's head protection then punches dots in. */
export function allBlack(bytes, blackBit) {
    const all = blackBit ? 0xff : 0x00;
    for (let i = 0; i < bytes.length; i++) {
        if (bytes[i] !== all) {
            return false;
        }
    }
    return true;
}

export function toBase64(bytes) {
    let s = "";
    for (let i = 0; i < bytes.length; i++) {
        s += String.fromCharCode(bytes[i]);
    }
    return btoa(s);
}

/** Send bytes to streamed job `id` in chunks of `chunk`; data(params) is the
 *  printer.data call. A chunk the hub has no room for (taken 0) goes again
 *  after a wait. stop() → true ends it (cancel). onSent(bytes) for progress. */
export async function streamJob(id, bytes, chunk, { data, stop = () => false, onSent = () => {}, wait } = {}) {
    const pause = wait || ((ms) => new Promise((r) => setTimeout(r, ms)));
    let off = 0;
    while (off < bytes.length) {
        if (stop()) {
            throw Object.assign(new Error("cancelled"), { cancelled: true });
        }
        const n = Math.min(chunk, bytes.length - off);
        const r = await data({ job: id, off, b64: toBase64(bytes.subarray(off, off + n)) });
        if (r.taken > 0) {
            off += r.taken;
            onSent(off);
        } else if (r.next > off) {
            off = r.next;   // a resend the hub had already taken
        } else {
            await pause(STREAM_RETRY_MS);
        }
    }
}
