'use strict';
// Framework-free persistence for revisioned review forms. No DOM, dataset,
// note roles, HTTP routes or source-normalization policy belongs in this layer.
(() => {
  function stable(value) {
    if (Array.isArray(value)) return '[' + value.map(stable).join(',') + ']';
    if (value && typeof value === 'object')
      return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + stable(value[k])).join(',') + '}';
    return JSON.stringify(value);
  }

  function sameValue(a, b) {
    if (a === b) return true;
    if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object' ||
        Array.isArray(a) !== Array.isArray(b)) return false;
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every(k =>
      Object.prototype.hasOwnProperty.call(b, k) && sameValue(a[k], b[k]));
  }

  class SnapshotSaver {
    constructor(options) {
      for (const key of ['capture', 'prepare', 'write', 'read', 'verify', 'operationId'])
        if (typeof options[key] !== 'function') throw new TypeError('Missing persistence callback: ' + key);
      this.options = options;
      this.state = structuredClone(options.initialState);
      this.sequence = 0;
      this.savedSequence = 0;
      this.pending = null;
    }

    get dirty() { return this.sequence !== this.savedSequence; }
    changed() { this.sequence++; }

    async flush() {
      this.options.assertReady?.();
      if (this.pending) {
        await this.pending;
        return this.dirty ? this.flush() : this.state;
      }
      if (!this.dirty) return this.state;
      // Capture the revision, sequence and all form values together, before any
      // hashing/network await can permit a newer edit to enter the form.
      const context = {
        sequence: this.sequence,
        previous: structuredClone(this.state),
        operation: this.options.operationId(),
        snapshot: structuredClone(this.options.capture()),
      };
      const work = Promise.resolve().then(() => this.persist(context));
      this.pending = work;
      this.options.onBusy?.(true);
      try { await work; }
      finally { this.pending = null; this.options.onBusy?.(false); }
      if (this.dirty && (this.options.canContinue?.() ?? true)) return this.flush();
      return this.state;
    }

    async persist(context) {
      const packet = await this.options.prepare(context.snapshot);
      let accepted;
      try { accepted = await this.options.write(packet, context); }
      catch (error) {
        // No second write, no merge, no retry budget hidden in the transport.
        // A lost response has exactly one chance for source-bound readback.
        try {
          accepted = await this.options.read(context);
          await this.options.verify(accepted, packet, context);
        } catch (_) { throw error; }
      }
      await this.options.verify(accepted, packet, context);
      this.state = structuredClone(accepted);
      this.savedSequence = context.sequence;
      this.options.onAccepted?.(structuredClone(this.state), {
        sequence: context.sequence,
        isCurrent: this.sequence === context.sequence,
      });
    }
  }

  const core = Object.freeze({ stable, sameValue, SnapshotSaver });
  if (typeof module !== 'undefined' && module.exports) module.exports = core;
  else globalThis.HTRReviewCore = core;
})();
