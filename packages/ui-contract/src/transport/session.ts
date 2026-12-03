/**
 * Token session shared by every IPX front end.
 *
 * The store owns only three things: the in-memory copy, one hydrate call, and a
 * serialised write queue. Where the bytes actually live (OS keychain, WebView
 * localStorage, test double) is the caller's choice, so the same class works in
 * Tauri, in the browser and in unit tests.
 */

export interface TokenPair {
  access: string | null;
  refresh: string | null;
}

/** Persistence port. Implementations must be idempotent and never throw on clear. */
export interface TokenStorage {
  load(): Promise<TokenPair>;
  save(pair: TokenPair): Promise<void>;
  clear(): Promise<void>;
}

export class SessionStore {
  #access: string | null = null;
  #refresh: string | null = null;
  #hydrate: Promise<void> | null = null;
  /**
   * Writes are serialised: an unauthorised logout and a following login can be
   * adjacent, and a later delete must not erase the token that was just saved.
   */
  #queue: Promise<void> = Promise.resolve();

  constructor(private readonly storage: TokenStorage) {}

  /** Load the persisted tokens once; concurrent callers share the same promise. */
  hydrate(): Promise<void> {
    this.#hydrate ??= (async () => {
      const pair = await this.storage.load();
      this.#access = pair.access;
      this.#refresh = pair.refresh;
    })();
    return this.#hydrate;
  }

  token(): string | null {
    return this.#access;
  }

  refreshToken(): string | null {
    return this.#refresh;
  }

  get authenticated(): boolean {
    return Boolean(this.#access);
  }

  async set(access: string, refresh?: string): Promise<void> {
    this.#access = access;
    this.#refresh = refresh ?? this.#refresh;
    const pair: TokenPair = { access: this.#access, refresh: this.#refresh };
    await this.#enqueue(() => this.storage.save(pair));
  }

  /** Keep the refresh token when the server rotates only the access token. */
  async setAccess(access: string): Promise<void> {
    this.#access = access;
    await this.#enqueue(() => this.storage.save({ access, refresh: this.#refresh }));
  }

  async clear(): Promise<void> {
    this.#access = null;
    this.#refresh = null;
    await this.#enqueue(() => this.storage.clear());
  }

  #enqueue(task: () => Promise<void>): Promise<void> {
    this.#queue = this.#queue.then(task, task);
    return this.#queue;
  }
}
