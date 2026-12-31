/** Why a command did not work. `code` is one of the protocol's error codes (section 6); `message` is
    one sentence for the model that says what to try next; `candidates` are labels that would work. */
export class CommandError extends Error {
  constructor(code, message, candidates) {
    super(message);
    this.name = "CommandError";
    this.code = code;
    if (candidates?.length) this.candidates = candidates.slice(0, 5);
  }
}
