// Endpoint detection only. A late final transcript doesn't restart the pause.
const ENDPOINT_MS = 400;
const INTERIM_MS = 650;

export class SpeechTurn {
  constructor() { this.reset(); }
  reset() {
    this.start = this.last = this.checked = this.finalAt = null;
    this.text = this.interim = '';
    this.changedAt = this.draftedAt = null;
    this.draft = '';
    this.previews = 0;
  }
  voice(now) {
    this.start ??= now;
    this.last = now;
  }
  receive(text, final, now) {
    if (!final && text === this.interim) return;
    if (!final || this.last === null || this.last <= this.finalAt) this.voice(now);
    this.changedAt = now;
    if (final) {
      this.finalAt = now;
      this.text = [this.text, text].filter(Boolean).join(' ');
      this.interim = '';
    } else this.interim = text;
    this.checked = null;
  }
  get preview() { return [this.text, this.interim].filter(Boolean).join(' '); }
  long(now) { return this.start !== null && now - this.start >= 80000; }
  nextDraft(now) {
    if (this.changedAt === null || this.draft === this.preview) return;
    if (this.draft) {
      this.draft = '';
      return ''; // Cancel a superseded draft even when throttled.
    }
    if (this.previews >= 3 || this.preview.length > 4000) return;
    if (this.interim && (this.previews >= 2 || this.preview.split(/\s+/).length < 3 ||
        now - this.changedAt < 160 || (this.draftedAt !== null && now - this.draftedAt < 2500))) return;
    this.draftedAt = now;
    this.previews++;
    this.draft = this.preview;
    return this.draft;
  }
  ready(now) {
    return this.last !== null && now - this.last >= (this.interim || !this.text ? INTERIM_MS : ENDPOINT_MS);
  }
}
