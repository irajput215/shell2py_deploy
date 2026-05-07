#!/usr/bin/env python3
"""Transpile simple shell scripts into Python.

Sharpie is shell to python Transpiler. It handles simple,
mostly line-oriented shell syntax: split each shell line into words,
translate known builtins/keywords, and fall back to subprocess.run()
for external commands.

Design overview:
  1. split_comment()  - strip trailing shell comments from a line
  2. tokenize()       - split a line into "words", each a list of
                        (text, quote_type) chunks so quoting context
                        is never lost
  3. Translator       - walks the token stream line by line and emits
                        Python, tracking indent level and which imports
                        are actually needed
"""

import builtins
import keyword
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Type aliases
#
# A shell word is broken into chunks before translation so that quote
# context is never lost. 

#   Chunk     – one (text, quote_type) pair inside a word.
#               quote_type is None (unquoted), 'single', 'double', or 'cmd'.
#   Word      – a single shell word made of one or more Chunks.
#   TokenList – all the words on one shell line.
#   Piece     – ('lit', text) or ('expr', python_expr) used while
#               building f-strings and concatenations.d
# ---------------------------------------------------------------------------

Chunk = tuple[str, Optional[str]]
Word = list[Chunk]
TokenList = list[Word]
Piece = tuple[str, str]

GLOB_CHARS = "*?[" # characters that make a word a glob pattern, needing glob.glob() expansion when echoed


# ---------------------------------------------------------------------------
# Tokeniser helpers
# ---------------------------------------------------------------------------

def split_comment(line: str) -> tuple[str, str]:
    """Split a shell line into (code, comment) at the first bare '#'.

    A '#' only starts a comment when it appears outside quotes AND is
    preceded by whitespace (or is the first character).  This prevents
    '$#' from being mistaken for a comment marker.

    Returns:
        (code_part, comment_part) – both strings; comment_part includes
        the leading '#'.  If there is no comment, comment_part is ''.
    """
    in_quote: Optional[str] = None   # None | 'single' | 'double' | 'backtick'
    escaped = False

    for i, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quote != "single":
            escaped = True
            continue

        # Track quote state so we know when '#' is inside a string.
        if ch == "'" and in_quote is None:
            in_quote = "single"
        elif ch == "'" and in_quote == "single":
            in_quote = None
        elif ch == '"' and in_quote is None:
            in_quote = "double"
        elif ch == '"' and in_quote == "double":
            in_quote = None
        elif ch == "`" and in_quote is None:
            in_quote = "backtick"
        elif ch == "`" and in_quote == "backtick":
            in_quote = None
        elif ch == "#" and in_quote is None:
            if i == 0 or line[i - 1].isspace():
                return line[:i].rstrip(), line[i:]

    return line.rstrip(), ""


def tokenize(text: str) -> TokenList :
    """Split shell source text into a list of words.

    Each word is a list of ``(text, quote)`` chunks where ``quote`` is:
      - None       – unquoted (variables and globs expand normally)
      - 'single'   – single-quoted (completely literal)
      - 'double'   – double-quoted (variables expand, globs do not)
      - 'cmd'      – backtick command substitution

    Example:
        tokenize('echo "hello $name"') --> [[('echo', None)], [('hello $name', 'double')]]
    """
    words: TokenList = []
    current_word: Word = []   # chunks for the word being built
    buf = ""                  # text accumulated since the last chunk boundary
    in_quote: Optional[str] = None
    i = 0

    while i < len(text):
        ch = text[i]

        # --- whitespace between words ---
        if in_quote is None and ch.isspace():
            if buf or current_word:
                if buf:
                    current_word.append((buf, None))
                    buf = ""
                words.append(current_word)
                current_word = []
            i += 1
            continue

        # --- $((…)) arithmetic: keep as one unquoted chunk ---
        if in_quote is None and text.startswith("$((", i):
            end = text.find("))", i + 3)
            if end != -1:
                buf += text[i:end + 2]
                i = end + 2
                continue

        # --- $(…) command substitution: keep as one unquoted chunk ---
        if in_quote is None and text.startswith("$(", i):
            end = _find_close_paren(text, i + 2)
            if end < len(text):
                buf += text[i:end + 1]
                i = end + 1
                continue

        # --- quote boundary characters ---
        if ch == "'" and in_quote is None:
            if buf:
                current_word.append((buf, None))
                buf = ""
            in_quote = "single"

        elif ch == "'" and in_quote == "single":
            current_word.append((buf, "single"))
            buf = ""
            in_quote = None

        elif ch == '"' and in_quote is None:
            if buf:
                current_word.append((buf, None))
                buf = ""
            in_quote = "double"

        elif ch == '"' and in_quote == "double":
            current_word.append((buf, "double"))
            buf = ""
            in_quote = None

        elif ch == "`" and in_quote != "single":
            if in_quote == "backtick":
                current_word.append((buf, "cmd"))
                buf = ""
                in_quote = None
            else:
                if buf:
                    current_word.append((buf, in_quote))
                    buf = ""
                in_quote = "backtick"

        else:
            buf += ch

        i += 1

    if buf or in_quote is not None:
        current_word.append((buf, in_quote if in_quote in ("single", "double") else None))
    if current_word:
        words.append(current_word)

    return words


def token_text(token: Word) -> str:
    #Return the raw text of a token
    return "".join(text for text, _ in token)


def _find_close_paren(text: str, start: int) -> int:
    """Return the index of the ')' that closes a $() substitution.

    Counts nested parentheses so inner $() calls are handled correctly.
    Returns len(text) if no matching ')' is found.
    """
    depth = 1
    i = start
    while i < len(text):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


# --------------------------------------------------------------------------------------------------------
# Small token-level helpers used by the translator methods to classify tokens and extract common patterns.
# --------------------------------------------------------------------------------------------------------

def is_assignment(tokens: TokenList) -> bool:
    # True when the token list is a single VAR=value assignment
    return (
        len(tokens) == 1
        and bool(re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', token_text(tokens[0])))
    )


def is_special_at(word: Word) -> bool:
    # True when the word is $@ or "$@" (expand to all positional args)
    return token_text(word) in ("$@", '"$@"')


def uses_positional(word: Word) -> bool:
    # True when a word references $0–$9 or $#.
    return any(re.search(r'\$[0-9#]', text) for text, _ in word)


def split_on_boolean_ops(tokens: TokenList) -> list:
    """Split a token list into chunks separated by && or ||.

    Returns a list where odd-indexed elements are the operator strings
    '&&' or '||' and even-indexed elements are token sub-lists.

    Example:
        split_on_boolean_ops([A, '&&', B, '||', C]) --> [[A], '&&', [B], '||', [C]]
    """
    parts: list = [[]]
    for tok in tokens:
        text = token_text(tok)
        if text in ("&&", "||"):
            parts.append(text)
            parts.append([])
        else:
            parts[-1].append(tok)
    return parts


def extract_redirects(tokens: TokenList) -> tuple[dict, TokenList]:
    """Separate I/O redirection tokens from the actual command tokens.

    Handles ``<``, ``>``, and ``>>`` (e.g. both ``>out`` and ``> out``).
    Returns:
        (redirects, command_tokens) , redirects is a dict with optional keys 'stdin', 'stdout', 'append'.
    """
    redirects: dict = {}
    command: TokenList = []
    i = 0
    while i < len(tokens):
        text = token_text(tokens[i])
        if text in ("<", ">", ">>") and i + 1 < len(tokens):
            # Detached form: ``> filename``
            if text == "<":
                redirects["stdin"] = tokens[i + 1]
            else:
                redirects["stdout"] = tokens[i + 1]
                redirects["append"] = (text == ">>")
            i += 2
        elif text.startswith(("<", ">")) and len(text) > 1:
            # Attached form: ``>filename``
            op = ">>" if text.startswith(">>") else text[0]
            filename = tokenize(text[len(op):])[0]
            if op == "<":
                redirects["stdin"] = filename
            else:
                redirects["stdout"] = filename
                redirects["append"] = (op == ">>")
            i += 1
        else:
            command.append(tokens[i])
            i += 1
    return redirects, command


def assignment_value_word(token: Word) -> Word:
    # Extract the value part of a VAR=value token as a word (chunk list).
    value: Word = []
    seen_equals = False
    for text, quote in token:
        if not seen_equals:
            if "=" not in text:
                continue
            after = text.split("=", 1)[1]
            seen_equals = True
            if after:
                value.append((after, quote))
        else:
            value.append((text, quote))
    return value


def simple_unquoted_variable(word: Word) -> Optional[str]:
    # If the word is exactly ``$name`` (unquoted), return 'name'; else None.
    if len(word) != 1 or word[0][1] is not None:
        return None
    m = re.fullmatch(r'\$([A-Za-z_][A-Za-z0-9_]*)', word[0][0])
    return m.group(1) if m else None


def literal_repr(word: Word) -> str:
    # Return ``repr(raw_text)`` for a word – used for glob patterns.
    return repr(token_text(word))


# ---------------------------------------------------------------------------
# Translator state as a dataclass
#
# Separating state into a dataclass makes the fields self-documenting and
# lets type checkers verify that every attribute is used correctly.
# The Translator class then holds one instance and updates it as it reads
# each shell line.
# ---------------------------------------------------------------------------

@dataclass
class TranslatorState:
    """All mutable state accumulated while translating one shell script.

    Attributes:
        imports:   Module names discovered during translation
        lines:     Generated Python body lines 
        indent:    Current indentation depth in units of 4 spaces.
        var_map:   Maps each shell variable name to a safe Python identifier.
                   Needed because shell names can clash with Python keywords
                   or builtins (e.g. 'list', 'print').
        glob_vars: Shell variable names whose current value is a glob pattern.
                   When echoed, these need glob.glob() expansion.
        cmd_vars:  Shell variable names assigned from command substitution.
                   When echoed, these need whitespace collapsing via
                   .strip().split() to match shell behaviour.
    """
    # dataclass fields with mutable default values must use default_factory to avoid shared mutable state between instances
    imports: set[str]       = field(default_factory=set) 
    lines: list[str]        = field(default_factory=list)
    indent: int             = 0
    var_map: dict[str, str] = field(default_factory=dict)
    glob_vars: set[str]     = field(default_factory=set)
    cmd_vars: set[str]      = field(default_factory=set)
    case_vars: list[str]    = field(default_factory=list)
    case_first: list[bool]  = field(default_factory=list)


# ---------------------------------------------------------------------------
# Main translator class
# ---------------------------------------------------------------------------

class Translator:
    """Converts one shell script to Python, line by line. All mutable state lives in ``self.state`` (a TranslatorState dataclass)."""

    def __init__(self) -> None:
        self.state = TranslatorState()

    # properties to access the current state fields more conveniently in translator methods without having to write self.state. everywhere
    # getter and setter for indent since it needs to be updated by translator methods, while other fields are only read or updated via their methods
    @property
    def imports(self) -> set[str]:
        return self.state.imports

    @property
    def lines(self) -> list[str]:
        return self.state.lines

    @property
    def indent(self) -> int:
        return self.state.indent

    @indent.setter
    def indent(self, value: int) -> None:
        self.state.indent = value

    @property
    def var_map(self) -> dict[str, str]:
        return self.state.var_map

    @property
    def glob_vars(self) -> set[str]:
        return self.state.glob_vars

    @property
    def cmd_vars(self) -> set[str]:
        return self.state.cmd_vars

    @property
    def case_vars(self) -> list[str]:
        return self.state.case_vars

    @property
    def case_first(self) -> list[bool]:
        return self.state.case_first

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def translate_file(self, path: str) -> str:
        #Read a shell script and return the complete Python source.
        with open(path, encoding="utf-8") as f:
            for raw_line in f:
                self._translate_line(raw_line.rstrip("\n"))

        return self._finish_translation()

    def translate_string(self, code: str) -> str:
        #Translate a string containing a shell script to Python source.
        for raw_line in code.splitlines():
            self._translate_line(raw_line.rstrip("\n"))

        return self._finish_translation()

    def _finish_translation(self) -> str:
        # Drop blank lines that appeared right after the shell shebang.
        while self.lines and self.lines[0] == "":
            self.lines.pop(0)

        header = ["#!/usr/bin/python3 -u"]
        if self.imports:
            header.append("")
            header.extend(f"import {m}" for m in sorted(self.imports))
        header.append("")

        return "\n".join(header + self.lines).rstrip() + "\n"

    # ------------------------------------------------------------------
    # Line classification and translation
    # ------------------------------------------------------------------

    def _translate_line(self, line: str) -> None:
        """Classify one shell line and emit the corresponding Python."""
        stripped = line.strip()

        # Skip the shell shebang.
        if stripped.startswith("#!"):
            return

        if stripped == "":
            self._emit()
            return

        code, comment = split_comment(line)

        if code.strip() == "":
            self._emit(comment.strip())
            return

        tokens = tokenize(code.strip())
        if not tokens:
            self._emit(comment.strip())
            return

        first = token_text(tokens[0])
        tail = (" " + comment.strip()) if comment else ""

        # --- Shell structural keywords that adjust indentation ---

        if first in ("do", "then"):
            return  # handled by the preceding for/if/while line

        if first in ("done", "fi"):
            self.indent = max(0, self.indent - 1)
            return

        if first == "else":
            self.indent = max(0, self.indent - 1)
            self._emit("else:" + tail)
            self.indent += 1
            return

        if first == "elif":
            self.indent = max(0, self.indent - 1)
            cond = self._condition_expr(tokens[1:])
            self._emit(f"elif {cond}:" + tail)
            self.indent += 1
            return

        # --- Case statements ---
        if first == "case":
            self.imports.add("fnmatch")
            word_expr = self._word_expr(tokens[1])
            var_name = f"match_var_{len(self.case_vars)}"
            self._emit(f"{var_name} = {word_expr}")
            self.case_vars.append(var_name)
            self.case_first.append(True)
            return

        if first == "esac":
            if self.case_vars:
                self.case_vars.pop()
                self.case_first.pop()
            return

        if first == ";;":
            self.indent = max(0, self.indent - 1)
            return

        if self.case_vars and code.strip().endswith(")"):
            pattern_text = code.strip()[:-1].strip()
            patterns = [p.strip() for p in pattern_text.split('|')]
            conds = []
            var = self.case_vars[-1]
            for p in patterns:
                conds.append(f"fnmatch.fnmatch(str({var}), {repr(p)})")
            cond = " or ".join(conds)
            
            is_first = self.case_first[-1]
            if is_first:
                self._emit(f"if {cond}:" + tail)
                self.case_first[-1] = False
            else:
                self._emit(f"elif {cond}:" + tail)
            self.indent += 1
            return

        # --- Structural blocks ---
        if first == "for":
            self._translate_for(tokens, tail)

        elif first == "if":
            self._emit(f"if {self._condition_expr(tokens[1:])}:" + tail)
            self.indent += 1

        elif first == "while":
            self._emit(f"while {self._condition_expr(tokens[1:])}:" + tail)
            self.indent += 1

        # --- Boolean chains ---
        elif len(split_on_boolean_ops(tokens)) > 1:
            self._emit(self._condition_expr(tokens) + tail)

        # --- Shell builtins ---
        elif first == "echo":
            redirects, cmd_tokens = extract_redirects(tokens)
            self._emit(self._echo_stmt_with_redirects(cmd_tokens[1:], redirects) + tail)

        elif first == "expr":
            redirects, cmd_tokens = extract_redirects(tokens)
            stmt = f"print({self._translate_expr_cmd(cmd_tokens[1:])})"
            self._emit(self._wrap_with_redirects(redirects, stmt, is_print=True) + tail)

        elif first == "exit":
            self.imports.add("sys")
            arg = self._exit_arg(tokens[1]) if len(tokens) > 1 else ""
            self._emit(f"sys.exit({arg})" + tail)

        elif first == "cd":
            self.imports.add("os")
            dest = (self._word_expr(tokens[1]) if len(tokens) > 1
                    else 'os.path.expanduser("~")')
            self._emit(f"os.chdir({dest})" + tail)

        elif first == "pwd":
            self.imports.add("os")
            redirects, cmd_tokens = extract_redirects(tokens)
            stmt = "print(os.getcwd())"
            self._emit(self._wrap_with_redirects(redirects, stmt, is_print=True) + tail)

        elif first == "read":
            if len(tokens) > 1:
                var = self._py_var(token_text(tokens[1]))
                self._emit(f"{var} = input()" + tail)

        elif first in ("test", "["):
            self._emit(self._test_expr(tokens) + tail)

        elif is_assignment(tokens):
            self._emit(self._assignment_stmt(tokens[0]) + tail)

        else:
            self._emit(self._command_stmt(tokens) + tail)

    # ------------------------------------------------------------------
    # Indented output helper
    # ------------------------------------------------------------------

    def _emit(self, line: str = "") -> None:
        if line:
            self.lines.append("    " * self.indent + line)
        else:
            self.lines.append("")

    # ------------------------------------------------------------------
    # Variable name sanitisation
    # ------------------------------------------------------------------

    def _py_var(self, shell_name: str) -> str:
        """Return a valid Python identifier for a shell variable name.

        Appends '_' when the name would clash with a Python keyword or
        builtin (e.g. shell variable 'list' --> Python 'list_').
        """
        if shell_name not in self.var_map:
            py_name = re.sub(r'\W', '_', shell_name)
            if keyword.iskeyword(py_name) or py_name in dir(builtins) or py_name in {"sys", "os", "glob", "subprocess"}:
                py_name += "_"
            self.var_map[shell_name] = py_name
        return self.var_map[shell_name]

    # ------------------------------------------------------------------
    # Assignment
    # ------------------------------------------------------------------

    def _assignment_stmt(self, token: Word) -> str:
        """Translate ``VAR=value`` into a Python assignment."""
        name, value = token_text(token).split("=", 1)

        # Remember whether this variable holds a glob pattern or a
        # command-substitution result, so echo knows how to expand it.
        if any(ch in value for ch in GLOB_CHARS):
            self.glob_vars.add(name)
        else:
            self.glob_vars.discard(name)

        value_word = assignment_value_word(token)
        if value_word and any(q == "cmd" for _, q in value_word):
            self.cmd_vars.add(name)
        else:
            self.cmd_vars.discard(name)

        rhs = self._word_expr(value_word) if value_word else repr("")
        if rhs.startswith("'") and rhs.endswith("'") and re.fullmatch(r"'-?[0-9]+'", rhs):
            rhs = rhs[1:-1]
        return f"{self._py_var(name)} = {rhs}"

    # ------------------------------------------------------------------
    # exit
    # ------------------------------------------------------------------

    def _exit_arg(self, word: Word) -> str:
        """Translate the exit status argument.  Numeric literals stay as ints."""
        text = token_text(word)
        if re.fullmatch(r'[+-]?[0-9]+', text):
            return text
        return self._word_expr(word)

    # ------------------------------------------------------------------
    # for loop
    # ------------------------------------------------------------------

    def _translate_for(self, tokens: TokenList, tail: str) -> None:
        """Translate ``for var in words`` into a Python for loop."""
        var = self._py_var(token_text(tokens[1]))
        # tokens: for  var  in  word1  word2 …
        words = tokens[3:] if len(tokens) > 3 and token_text(tokens[2]) == "in" else []
        iterable = self._words_iterable(words)
        self._emit(f"for {var} in {iterable}:" + tail)
        self.indent += 1

    def _needs_splitting(self, word: Word) -> bool:
        """True if the word contains unquoted expansions requiring word-splitting."""
        for text, quote in word:
            if quote == "cmd":
                return True
            if quote is None and "$" in text:
                return True
        return False

    def _words_iterable(self, words: TokenList) -> str:
        """Build the Python iterable expression for a for-loop word list."""
        if not words:
            return "[]"

        # Simple case: all plain words → a readable list of string literals.
        if all(self._is_plain_word(w) for w in words):
            items = ", ".join(repr(token_text(w)) for w in words)
            return f"[{items}]"

        # Mixed case: combine glob expansions, sys.argv, and literals.
        parts: list[str] = []
        for word in words:
            if self._is_unquoted_glob(word):
                self.imports.add("glob")
                parts.append(f"sorted(glob.glob({self._word_expr(word)}))")
            elif is_special_at(word):
                self.imports.add("sys")
                parts.append("sys.argv[1:]")
            elif self._needs_splitting(word):
                parts.append(f"str({self._word_expr(word)}).split()")
            else:
                parts.append(f"[{self._word_expr(word)}]")
        return parts[0] if len(parts) == 1 else " + ".join(parts)

    # ------------------------------------------------------------------
    # echo --> print
    # ------------------------------------------------------------------

    def _wrap_with_redirects(self, redirects: dict, stmt: str, is_print: bool = False) -> str:
        if not redirects:
            return stmt

        managers = []
        if "stdin" in redirects:
            managers.append(f"open({self._word_expr(redirects['stdin'])}) as f_in")

        if "stdout" in redirects:
            mode = "a" if redirects.get("append") else "w"
            managers.append(f"open({self._word_expr(redirects['stdout'])}, {mode!r}) as f")
            if is_print:
                if stmt == "print()":
                    stmt = "print(file=f)"
                else:
                    stmt = stmt[:-1] + ", file=f)"

        if managers:
            return f"with {', '.join(managers)}: {stmt}"
        return stmt

    def _echo_stmt_with_redirects(self, words: TokenList, redirects: dict) -> str:
        """Translate ``echo [words…]`` into a ``print(…)`` call."""
        # Handle ``echo -n`` (suppress trailing newline).
        end_arg = ""
        if words and token_text(words[0]) == "-n":
            words = words[1:]
            end_arg = ', end=""'

        if not words:
            base_print = f"print({end_arg.lstrip(', ')})" if end_arg else "print()"
            return self._wrap_with_redirects(redirects, base_print, is_print=True)

        # Try each strategy from most readable to least.
        expr = (self._echo_print_args(words)
                or self._echo_all_plain(words)
                or self._echo_single_word(words)
                or self._echo_fstring(words)
                or self._echo_concat(words))

        base_print = f"print({expr}{end_arg})"
        return self._wrap_with_redirects(redirects, base_print, is_print=True)

    def _echo_all_plain(self, words: TokenList) -> Optional[str]:
        """All-literal words → a single quoted string."""
        if all(self._is_plain_word(w) for w in words):
            return repr(" ".join(token_text(w) for w in words))
        return None

    def _echo_single_word(self, words: TokenList) -> Optional[str]:
        """Single word that maps to a simple Python expression."""
        if len(words) != 1:
            return None
        word = words[0]
        var_name = simple_unquoted_variable(word)
        if var_name in self.cmd_vars:
            # Command-substitution variables need whitespace collapsing.
            return f"' '.join({self._py_var(var_name)}.strip().split())"
        return self._simple_expr(word)

    def _echo_fstring(self, words: TokenList) -> Optional[str]:
        """Multiple variable references → a single f-string."""
        # Skip if any word uses positional params or $@ (needs special handling).
        if any(uses_positional(w) or is_special_at(w) for w in words):
            return None
        chunks: list[str] = []
        total_vars = 0
        for word in words:
            chunk, n_vars = self._word_to_fstring_chunk(word)
            if chunk is None:
                return None
            total_vars += n_vars
            chunks.append(chunk)
        # Only use an f-string when there is actually something to interpolate.
        if total_vars < 2:
            return None
        return "f" + repr(" ".join(chunks))

    def _echo_print_args(self, words: TokenList) -> Optional[str]:
        """Several words each translatable individually → print(a, b, c)."""
        args: list[str] = []
        for word in words:
            expr = self._simple_expr(word)
            if expr is None:
                return None
            args.append(expr)
        return ", ".join(args)

    def _echo_concat(self, words: TokenList) -> str:
        """Fallback: join pieces with ' + ' + ' '."""
        pieces = [self._echo_piece(w) for w in words]
        expr = pieces[0]
        for piece in pieces[1:]:
            expr = f"{expr} + ' ' + {piece}"
        return expr

    # ------------------------------------------------------------------
    # echo helper: one word --> Python expression
    # ------------------------------------------------------------------

    def _echo_piece(self, word: Word) -> str:
        """Translate one echo word, handling globs and $@ specially."""
        if self._is_unquoted_glob(word):
            self.imports.add("glob")
            return f'" ".join(sorted(glob.glob({self._word_expr(word)})))'
        var_name = simple_unquoted_variable(word)
        if var_name in self.glob_vars:
            self.imports.add("glob")
            return f'" ".join(sorted(glob.glob({self._py_var(var_name)})))'
        if is_special_at(word):
            self.imports.add("sys")
            return '" ".join(sys.argv[1:])'
        return self._word_expr(word)

    def _simple_expr(self, word: Word) -> Optional[str]:
        """Return a Python expression for a word, or None if too complex."""
        if self._is_unquoted_glob(word):
            return None
        text = token_text(word)
        # Plain text with no variables or command substitutions.
        if "$" not in text and all(q != "cmd" for _, q in word):
            return repr(text)
        # Single-chunk unquoted variable reference like ``$name``.
        if len(word) == 1 and word[0][1] is None and text.startswith("$"):
            expr, end = self._variable_expr(text, 0)
            if expr is not None and end == len(text):
                return expr
        return None

    def _word_to_fstring_chunk(self, word: Word) -> tuple[Optional[str], int]:
        """Convert a word into an f-string interior chunk.

        Returns (chunk_str, variable_count) or (None, 0) if not possible.
        """
        text = token_text(word)
        if self._is_unquoted_glob(word) or "`" in text or "$(" in text:
            return None, 0

        chunk = ""
        n_vars = 0
        i = 0
        while i < len(text):
            if text[i] != "$":
                # Escape braces so they are literal inside the f-string.
                chunk += text[i].replace("{", "{{").replace("}", "}}")
                i += 1
                continue
            m = re.match(r'\$([A-Za-z_][A-Za-z0-9_]*)', text[i:])
            if not m:
                return None, 0
            chunk += "{" + self._py_var(m.group(1)) + "}"
            n_vars += 1
            i += len(m.group(0))

        return chunk, n_vars

    # ------------------------------------------------------------------
    # Conditions: if / while / test / [
    # ------------------------------------------------------------------

    def _action_expr(self, tokens: TokenList) -> str:
        if not tokens:
            return "False"
        first = token_text(tokens[0])
        if first in ("test", "["):
            return self._test_expr(tokens)
        if first == "echo":
            redirects, cmd_tokens = extract_redirects(tokens)
            stmt = self._echo_stmt_with_redirects(cmd_tokens[1:], redirects)
            return f"({stmt} is None)"
        if first == "expr":
            redirects, cmd_tokens = extract_redirects(tokens)
            stmt = f"print({self._translate_expr_cmd(cmd_tokens[1:])})"
            stmt = self._wrap_with_redirects(redirects, stmt, is_print=True)
            return f"({stmt} is None)"
        if first == "exit":
            self.imports.add("sys")
            arg = self._exit_arg(tokens[1]) if len(tokens) > 1 else ""
            return f"(sys.exit({arg}) or True)"
        if first == "cd":
            self.imports.add("os")
            dest = self._word_expr(tokens[1]) if len(tokens) > 1 else 'os.path.expanduser("~")'
            return f"(os.chdir({dest}) is None)"
        if first == "pwd":
            self.imports.add("os")
            redirects, cmd_tokens = extract_redirects(tokens)
            stmt = self._wrap_with_redirects(redirects, "print(os.getcwd())", is_print=True)
            return f"({stmt} is None)"
            
        self.imports.add("subprocess")
        redirects, cmd_tokens = extract_redirects(tokens)
        return f"(not {self._argv_expr(cmd_tokens, redirects=redirects)}.returncode)"

    def _condition_expr(self, tokens: TokenList) -> str:
        """Translate a shell condition, including ``&&`` and ``||`` chains."""
        parts = split_on_boolean_ops(tokens)

        if len(parts) == 1:
            return self._action_expr(parts[0])

        expr = self._action_expr(parts[0])
        i = 1
        while i < len(parts):
            op = "and" if parts[i] == "&&" else "or"
            expr = f"{expr} {op} {self._action_expr(parts[i + 1])}"
            i += 2
        return expr

    def _test_expr(self, tokens: TokenList) -> str:
        """Translate the POSIX ``test`` / ``[`` builtin to a Python expression.

        Handles the most common unary and binary test operators.
        Falls back to a subprocess call for anything unrecognised.
        """
        # Strip leading 'test' or '[' and trailing ']'.
        if tokens and token_text(tokens[0]) in ("test", "["):
            tokens = tokens[1:]
        if tokens and token_text(tokens[-1]) == "]":
            tokens = tokens[:-1]

        parts: list[TokenList] = []
        current: TokenList = []
        for t in tokens:
            if token_text(t) in ("-a", "-o"):
                if current:
                    parts.append(current)
                parts.append([t])
                current = []
            else:
                current.append(t)
        if current:
            parts.append(current)

        if len(parts) > 1:
            expr = self._eval_test_condition(parts[0])
            i = 1
            while i < len(parts):
                op = "and" if token_text(parts[i][0]) == "-a" else "or"
                next_expr = self._eval_test_condition(parts[i + 1]) if i + 1 < len(parts) else "False"
                expr = f"({expr}) {op} ({next_expr})"
                i += 2
            return expr
        else:
            return self._eval_test_condition(tokens)

    def _eval_test_condition(self, tokens: TokenList) -> str:
        texts = [token_text(t) for t in tokens]

        if not tokens:
            return "False"

        # Unary: single operand → truthy string test.
        if len(tokens) == 1:
            return f"{self._word_expr(tokens[0])} != ''"

        # Unary operator + operand.
        if len(tokens) == 2:
            op, arg = texts[0], self._word_expr(tokens[1])
            if op == "-z":
                return f"{arg} == ''"
            if op == "-n":
                return f"{arg} != ''"
            if op in ("-r", "-w", "-x"):
                self.imports.add("os")
                flag = {"-r": "os.R_OK", "-w": "os.W_OK", "-x": "os.X_OK"}[op]
                return f"os.access({arg}, {flag})"
            if op in ("-e", "-f", "-d"):
                self.imports.add("os")
                fn = {"-e": "exists", "-f": "isfile", "-d": "isdir"}[op]
                return f"os.path.{fn}({arg})"

        # Binary: left op right.
        if len(tokens) == 3:
            left = self._word_expr(tokens[0])
            op = texts[1]
            right = self._word_expr(tokens[2])

            if op in ("=", "=="):
                return f"{left} == {right}"
            if op == "!=":
                return f"{left} != {right}"
            if op in ("-eq", "-ne", "-lt", "-le", "-gt", "-ge"):
                py_op = {"-eq": "==", "-ne": "!=", "-lt": "<",
                         "-le": "<=", "-gt": ">", "-ge": ">="}[op]

                def _as_int(expr: str) -> str:
                    if re.fullmatch(r"'-?[0-9]+'", expr):
                        return expr[1:-1]
                    if re.fullmatch(r"-?[0-9]+", expr) or expr.startswith("len("):
                        return expr
                    return f"int({expr})"

                return f"{_as_int(left)} {py_op} {_as_int(right)}"

        # Anything else: run test as a command and check its exit code.
        test_tok: Word = [("test", None)]
        self.imports.add("subprocess")
        return f"(not {self._argv_expr([test_tok] + tokens)}.returncode)"

    # ------------------------------------------------------------------
    # External commands
    # ------------------------------------------------------------------

    def _command_stmt(self, tokens: TokenList) -> str:
        #Translate an external command, handling simple I/O redirection.
        self.imports.add("subprocess")
        redirects, cmd_tokens = extract_redirects(tokens)
        return self._argv_expr(cmd_tokens, redirects=redirects)

    def _argv_expr(self, tokens: TokenList, redirects: dict = None) -> str:
        #Build a ``subprocess.run([…])`` call for the given tokens.
        literal_items: list[str] = []
        list_parts: list[str] = []

        def flush_literals() -> None:
            if literal_items:
                list_parts.append("[" + ", ".join(literal_items) + "]")
                literal_items.clear()

        for tok in tokens:
            if self._is_unquoted_glob(tok):
                flush_literals()
                self.imports.add("glob")
                list_parts.append(f"sorted(glob.glob({self._word_expr(tok)}))")
            elif is_special_at(tok):
                flush_literals()
                self.imports.add("sys")
                list_parts.append("sys.argv[1:]")
            else:
                expr = self._word_expr(tok)
                if expr.startswith(("'[", '"', "'", 'f"', "f'")):
                    literal_items.append(expr)
                else:
                    literal_items.append(f"str({expr})")

        flush_literals()
        argv = " + ".join(list_parts) if list_parts else "[]"
        
        kwargs = []
        if redirects:
            if "stdin" in redirects:
                kwargs.append(f"stdin=open({self._word_expr(redirects['stdin'])})")
            if "stdout" in redirects:
                mode = "a" if redirects.get("append") else "w"
                kwargs.append(f"stdout=open({self._word_expr(redirects['stdout'])}, {mode!r})")
                
        kw_str = ", ".join(kwargs)
        if kw_str:
            kw_str = ", " + kw_str
            
        return f"subprocess.run({argv}{kw_str})"

    # ------------------------------------------------------------------
    # Word --> Python expression
    # ------------------------------------------------------------------

    def _word_expr(self, word: Word) -> str:
        """Translate one shell word (list of chunks) into a Python expression.

        Combines literal text, variable expansions, and command substitutions
        into either a plain string literal or an f-string.
        """
        # Expand each chunk into (kind, value) Pieces:
        #   ('lit', 'hello')  – literal text
        #   ('expr', 'name_') – Python sub-expression to interpolate
        pieces: list[Piece] = []
        for text, quote in word:
            if quote == "single":
                pieces.append(("lit", text))
            elif quote == "cmd":
                pieces.append(("expr", self._command_subst(text)))
            else:
                pieces.extend(self._expand_text(text))

        if not pieces:
            return repr("")

        # Single expression with no surrounding text → return it directly.
        if len(pieces) == 1 and pieces[0][0] == "expr":
            return pieces[0][1]

        # All literals → one plain string.
        if all(kind == "lit" for kind, _ in pieces):
            return repr("".join(v for _, v in pieces))

        # Mixed → f-string.
        inner = ""
        for kind, value in pieces:
            if kind == "lit":
                inner += value.replace("{", "{{").replace("}", "}}")
            else:
                inner += "{" + value + "}"
        return "f" + repr(inner)

    def _expand_text(self, text: str) -> list[Piece]:
        """Break unquoted/double-quoted text into Pieces.

        Handles ``$((...))`` arithmetic, ``$(...)`` substitution, and ``$name``.
        """
        pieces: list[Piece] = []
        i = 0
        while i < len(text):
            if text.startswith("$((", i):
                end = text.find("))", i + 3)
                arith = self._translate_arith(text[i + 3:end])
                pieces.append(("expr", arith))
                i = end + 2

            elif text.startswith("$(", i):
                end = _find_close_paren(text, i + 2)
                pieces.append(("expr", self._command_subst(text[i + 2:end])))
                i = end + 1

            elif text[i] == "$":
                expr, new_i = self._variable_expr(text, i)
                if expr is None:
                    pieces.append(("lit", "$"))
                    i += 1
                else:
                    pieces.append(("expr", expr))
                    i = new_i

            else:
                start = i
                while i < len(text) and text[i] != "$":
                    i += 1
                pieces.append(("lit", text[start:i]))

        return pieces

    def _variable_expr(self, text: str, i: int) -> tuple[Optional[str], int]:
        """Translate the shell variable reference starting at text[i].

        Returns (python_expr, next_index) or (None, i) if not a variable.
        """
        if i + 1 >= len(text):
            return None, i

        ch = text[i + 1]

        # Special single-character variables.
        if ch in "#@0123456789":
            self.imports.add("sys")
        if ch == "#":
            return "len(sys.argv[1:])", i + 2
        if ch == "@":
            return '" ".join(sys.argv[1:])', i + 2
        if ch.isdigit():
            return f"sys.argv[{ch}]", i + 2

        # ${name} braced form.
        if ch == "{":
            end = text.find("}", i + 2)
            name = text[i + 2:end]
            if name == "#":
                self.imports.add("sys")
                return "len(sys.argv[1:])", end + 1
            if name == "@":
                self.imports.add("sys")
                return '" ".join(sys.argv[1:])', end + 1
            if name.isdigit():
                self.imports.add("sys")
                return f"sys.argv[{name}]", end + 1
            if name == "PWD":
                self.imports.add("os")
                return "os.getcwd()", end + 1
            return self._py_var(name), end + 1

        # $name unbraced form.
        m = re.match(r'\$([A-Za-z_][A-Za-z0-9_]*)', text[i:])
        if m:
            name = m.group(1)
            if name == "PWD":
                self.imports.add("os")
                return "os.getcwd()", i + len(m.group(0))
            return self._py_var(name), i + len(m.group(0))

        return None, i

    # ------------------------------------------------------------------
    # Command substitution and arithmetic
    # ------------------------------------------------------------------

    def _command_subst(self, cmd: str) -> str:
        """Translate a backtick or ``$(cmd)`` substitution."""
        tokens = tokenize(cmd.strip())
        if tokens:
            first = token_text(tokens[0])
            if first == "expr":
                return self._translate_expr_cmd(tokens[1:])
            if first == "pwd":
                self.imports.add("os")
                return "os.getcwd()"

        self.imports.add("subprocess")
        argv = self._argv_list_expr(tokens)
        return f"subprocess.run({argv}, text=True, stdout=subprocess.PIPE).stdout.rstrip()"

    def _argv_list_expr(self, tokens: TokenList) -> str:
        """Build the argv list for a command substitution call."""
        def _str_expr(tok) -> str:
            expr = self._word_expr(tok)
            if expr.startswith(("'[", '"', "'", 'f"', "f'")):
                return expr
            return f"str({expr})"

        # Simple case: no globs or $@ → one compact list.
        if all(not self._is_unquoted_glob(t) and not is_special_at(t) for t in tokens):
            items = ", ".join(_str_expr(t) for t in tokens)
            return f"[{items}]"

        parts: list[str] = []
        for tok in tokens:
            if is_special_at(tok):
                self.imports.add("sys")
                parts.append("sys.argv[1:]")
            elif self._is_unquoted_glob(tok):
                self.imports.add("glob")
                parts.append(f"sorted(glob.glob({self._word_expr(tok)}))")
            else:
                parts.append(f"[{_str_expr(tok)}]")
        return " + ".join(parts) if parts else "[]"

    def _translate_expr_cmd(self, tokens: TokenList) -> str:
        """Translate an expr command into Python arithmetic."""
        parts: list[str] = []
        for tok in tokens:
            t = token_text(tok)
            if t in ("+", "-", "*", "/", "%"):
                if t == "/":
                    parts.append("//")
                else:
                    parts.append(t)
            else:
                expr = self._word_expr(tok)
                if re.fullmatch(r"'-?[0-9]+'", expr):
                    parts.append(expr[1:-1])
                elif re.fullmatch(r"-?[0-9]+", expr) or expr.startswith("len("):
                    parts.append(expr)
                else:
                    parts.append(f"int({expr})")
        return " ".join(parts)

    def _translate_arith(self, expr: str) -> str:
        """Translate a shell arithmetic expression to Python.

        The main differences:
          - Shell uses single ``/`` for integer division; Python needs ``//``.
          - Shell variables don't need a ``$`` inside ``$(( ))``.
        """
        # Replace $name with the Python variable name.
        expr = re.sub(
            r'\$([A-Za-z_][A-Za-z0-9_]*)',
            lambda m: self._py_var(m.group(1)),
            expr.strip(),
        )

        expr = re.sub(r'(?<!/)/(?!/)', '//', expr)
        expr = re.sub(
            r'\b[A-Za-z_][A-Za-z0-9_]*\b',
            lambda m: f"int({self._py_var(m.group(0))})",
            expr,
        )
        return expr

    def _is_plain_word(self, word: Word) -> bool:
        """True when a word has no quotes, variables, or substitutions."""
        if self._is_unquoted_glob(word):
            return False
        return all(q is None and "$" not in text for text, q in word)

    def _is_unquoted_glob(self, word: Word) -> bool:
        """True when an unquoted chunk contains shell glob characters."""
        return any(
            q is None and any(ch in text for ch in GLOB_CHARS)
            for text, q in word
        )


def main() -> None:
    if len(sys.argv) != 2:
        print(f"usage: {os.path.basename(sys.argv[0])} script.sh", file=sys.stderr)
        sys.exit(1)
    print(Translator().translate_file(sys.argv[1]), end="")


if __name__ == "__main__":
    main()