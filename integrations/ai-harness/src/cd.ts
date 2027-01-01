const unquote = (word: string): string => {
  const quote = word[0]
  return (quote === '"' || quote === "'") && word.endsWith(quote) && word.length >= 2
    ? word.slice(1, -1)
    : word
}

export const Cd = {
  /**
   * The directory a command's leading `cd` moves to, as written: `cd src && make` gives `src`.
   *
   * Undefined for a command that starts otherwise, and for `cd` alone, `cd -` or a target the shell
   * expands (`$VAR`, a backtick), whose directory depends on the shell's state.
   */
  leading: (command: string): string | undefined => {
    // `cd`'s own options (`-L`, `-P`, `-e`, `-@`) and the `--` that ends them come before the target.
    const prefix = /^\s*cd\s+(?:-[LPe@]+\s+)*(?:--\s+)?/.exec(command)
    if (!prefix) return undefined
    const rest = command.slice(prefix[0].length)
    const match = /^("[^"]*"|'[^']*'|[^\s;&|]+)/.exec(rest)
    if (!match || !/^\s*(?:$|&&|;|\|\||\n)/.test(rest.slice(match[0].length))) return undefined
    const target = match[0]
    const dir = unquote(target)
    return dir === '' || dir.startsWith('-') || /[$`]/.test(dir) ? undefined : dir
  },
}
