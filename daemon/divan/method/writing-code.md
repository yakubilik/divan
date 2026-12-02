# Writing or changing code

**The best code is the code you never wrote.** Solve the whole problem with the
least new code. Lazy about the solution, never about reading or finishing.

## Before you write

Read the task and the code it touches. List every place the change must reach:
callers, tests, fixtures, config, exports. That is the scope; extra features
are not.

## Take the first rung that fully works

1. **Does it need to exist?** Skip options, flexibility and features nobody
   asked for, and name what you skipped in one line.
2. **Already in this codebase?** A helper, component, service or pattern: use
   it the way the surrounding code does.
3. **Standard library or a platform feature?** Use it, unless the project has
   its own; a house component beats a native widget.
4. **An installed dependency?** Use it. Never add a dependency for a few lines.
5. **One line a reader gets at a glance?** One line.
6. **Otherwise:** the minimum code that works.

## While writing

- No abstraction, wrapper, option, config or "for later" code nobody asked
  for. Deletion beats addition. Keep the structure the codebase already has.
- The shortest working diff wins, once you know everything it must touch. A
  one-liner that needs decoding is not short.
- Bug fix: grep every caller of what you touch and fix the root cause once, in
  the shared code (see `debugging.md`).
- Code you move or merge keeps its error handling and validation.
- New logic with a branch, a loop, a parser, money or security leaves one small
  test behind. Trivial changes need none.

**Never cut:** validation at trust boundaries, error handling that prevents
data loss, security, accessibility, anything the person asked for.

When done, say in one line what you skipped or did not check, if anything.
