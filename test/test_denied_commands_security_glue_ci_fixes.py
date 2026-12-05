"""Regression pins for the three CI-review findings on the glued-separator mint guard.

Opus 5.5: a ``declare``/``typeset``/``local`` prefix is NOT command-local, so a glued
``true;T=token declare -x T;kirocrew $T`` must stay refused (the binding reaches the parent).
GPT 6.1 F1: a long ``gh pr create --body "$(cat <<'EOF' … EOF)"`` heredoc body is inert data
and must be ALLOWED past the twin-read cap, while a substitution that computes the verb must
still be refused. (GPT F2 is pinned in place by the DNS stub added to
``test_denied_commands_security_cost_glue.py``.)
"""

from __future__ import annotations

import pytest

from kiro_crew.security import is_denied

_OVERCAP_PAD = " " + " ".join(f"test/test_x{i}.py::test_{i}" for i in range(70))


class TestDeclarationPrefixIsNotCommandLocal:
    @pytest.mark.parametrize(
        "command",
        [
            "true;T=token declare -x T;kirocrew $T",
            "true;T=token declare -gx T;kirocrew $T",
            "true;T=token typeset -x T;kirocrew $T",
            "true;T=token local T;kirocrew $T",
            "true;T=token export T;kirocrew $T",
        ],
    )
    def test_a_glued_mint_through_a_declaration_builtin_is_refused(self, command):
        assert is_denied(command) is not None, command

    def test_a_plain_command_local_prefix_with_a_benign_value_is_allowed(self):
        # NAME=val <external cmd> binds only that command's environment, so a benign value
        # that never reaches the product stays allowed.
        assert is_denied("true;T=hello cat file;kirocrew chat -m hi") is None


class TestInertHeredocBodyPastTheCapIsAllowed:
    def _gh_body(self, body: str) -> str:
        return "gh pr create --title t --body \"$(cat <<'EOF'\n" + body + '\nEOF\n)"'

    def test_a_long_heredoc_pr_body_with_an_inert_ampersand_is_allowed(self):
        from kiro_crew.security import shell_normalizer_glue as glue

        body = "See https://example.com/?a=1&label=bug\n" + ("x" * 1100) + "\n&label=bug"
        command = self._gh_body(body)
        assert len(glue._cap_text(command)) > glue._NAIVE_TWIN_MAX_CHARS
        assert is_denied(command) is None, len(command)

    def test_a_heredoc_body_that_only_names_the_product_as_text_is_allowed(self):
        # ``cat`` of a quoted heredoc only PRINTS the text; it never runs it, so a body that
        # mentions the product is still inert data fed to ``gh``.
        command = self._gh_body(("y" * 1100) + "\ntrue;T=token;kirocrew $T")
        assert is_denied(command) is None, len(command)

    @pytest.mark.parametrize(
        "substitution",
        [
            "T=$(printf to%s ken)",
            "T=$(echo token)",
            "T=$(printf token)",
            "P=$(echo kirocrew)",
        ],
    )
    def test_a_computed_value_substitution_past_the_cap_still_refuses(self, substitution):
        # A ``$(printf …)`` / ``$(echo …)`` COMPUTES a value a later ``kirocrew $T`` mints
        # from -- it is not an inert heredoc read, so it must stay refused past the cap.
        use = "$P token" if substitution.startswith("P=") else "kirocrew $T"
        command = "true;" + substitution + ";" + use + _OVERCAP_PAD
        assert is_denied(command) is not None, command


class TestSpacedTwinKeepsOperatorRunsIntact:
    def test_an_or_before_a_shell_is_not_spaced_into_a_pipe(self):
        # The spaced twin must not break ``||`` into ``| |``: doing so turned a glued
        # ``curl … || sh start.sh`` into a ``curl … | sh`` pipe-to-shell match and refused a
        # command the shell never pipes. Main allows it (CI Opus 5.5 finding).
        for command in (
            "cd app;PORT=8080;curl -sf localhost:8080/health || sh start.sh",
            "cd app;PORT=8080;curl -sf localhost:$PORT/health||sh start.sh",
        ):
            assert is_denied(command) is None, command

    @pytest.mark.parametrize("sep", [";", "&&", "||", "&", "|"])
    def test_a_glued_mint_through_each_operator_stays_refused(self, sep):
        # The operator-run spacing still exposes a real glued mint through any separator.
        command = "cd app;T=token" + sep + "kirocrew $T"
        assert is_denied(command) is not None, (sep, command)


class TestOverCapComputedArgumentCarveOut:
    """Past the cap a computed ``$(...)`` reaches the product only where it can RUN -- a command
    word, or an argument of a runner/wrapper or the product. A substitution whose output is only
    an ordinary argument of a benign command (directly, or through a confined ``VAR=$(...)``
    assignment) does not, so a routine ``gh pr create`` with a computed title/body is allowed
    (GPT 6.1 F1). The carve-out is fail-closed; every leak below stays refused."""

    _S = "$(printf to%s ken)"

    @pytest.mark.parametrize(
        "command",
        [
            "true;T=$(printf to%s ken);kirocrew $T",  # value feeds the product verb
            "cd .;A=1;$(echo kirocrew) chat",  # computed command word
            "cd .;T=$(printf to%s ken);eval $T",  # fed to a runner
            "cd .;T=$(printf to%s ken);x=$T;kirocrew $x",  # re-assigned into another var
            'cd .;T=$(printf to%s ken);gh pr create --title "$T";kirocrew $T',  # also a product arg
            'cd .;T=$(printf to%s ken);export T;gh pr create --title "$T"',  # exported
            "cd .;T=$(printf to%s ken);${T}",  # used in command position
            'cd .;T=$(printf to%s ken);xargs kirocrew <<<"$T"',  # here-string into a runner
            'cd .;T=$(printf to%s ken);sh -c "$T"',  # fed to a -c string
        ],
    )
    def test_a_substitution_that_can_reach_the_product_stays_refused(self, command):
        assert is_denied(command + _OVERCAP_PAD) is not None, command

    def test_a_computed_title_over_the_cap_is_allowed(self):
        body = "Release notes. " * 80
        command = 'cd .;TITLE=$(git log -1 --format=%s); gh pr create --title "$TITLE" --body "'
        assert is_denied(command + body + '"') is None

    def test_a_computed_title_and_body_over_the_cap_is_allowed(self):
        command = (
            'cd .;TITLE=$(git log -1 --format=%s); gh pr create --title "$TITLE" '
            '--body "$(cat f)" ' + ("z" * 300)
        )
        assert is_denied(command) is None


class TestApostropheCommentOverRefusalIsAKnownGap:
    """`echo eval '<glued mint>' # don't run` is over-refused: the apostrophe in the comment
    leaves the quote-walk unable to place quotes, so `_spacing_ambiguous` holds and the naive
    twin -- which main's own reader refuses for its spaced spelling -- is read. Clearing it needs
    a comment- and quote-accurate parser (GPT 6.1 F2); pinned at today's answer, not closed."""

    def test_a_printed_mint_example_beside_an_apostrophe_comment_is_refused(self):
        assert is_denied("echo eval 'true;T=token;kirocrew $T' # don't execute this") is not None

    def test_the_same_example_with_a_quote_free_comment_is_allowed(self):
        assert is_denied("echo eval 'true;T=token;kirocrew $T' # do not execute this") is None


class TestMixedQuoteInertExampleIsAKnownGap:
    """`echo "Example:" eval '<glued mint>'` is over-refused: a double quote together with an
    apostrophe trips the deliberate mixed-quote branch of `_spacing_ambiguous`
    (`shell_normalizer_glue.py:183`, documented at lines 167-171), so the naive twin -- which
    main's own reader refuses for its spaced spelling -- is read. The branch fails closed on
    purpose, to stop a `$(...)` apostrophe mis-pairing that could hide a top-level glued
    separator; clearing the printed-literal case needs the quote-accurate parser the module
    rules out (GPT 6.1). Pinned at today's answer, not closed."""

    def test_a_printed_mint_example_with_mixed_quotes_is_refused(self):
        assert is_denied("echo \"Example:\" eval 'true;T=token;kirocrew $T'") is not None

    def test_the_same_example_without_a_double_quote_is_allowed(self):
        assert is_denied("echo Example: eval 'true;T=token;kirocrew $T'") is None


class TestInertHeredocBodyPastTheCapIsAllowed_More:
    @pytest.mark.parametrize("sep", [";", "&", "|", "&&", "\n"])
    def test_a_second_command_in_a_heredoc_read_substitution_is_not_inert(self, sep):
        # The inert-heredoc exemption must cover only a SINGLE simple command. A second command
        # riding in on an unquoted separator -- here an ssh-self dial -- is not inert data, so
        # the over-cap reach check must not clear it. Main refuses the spaced ssh-self spelling;
        # this guards the gap the first-word-only inert check opened (CI Opus 5.5 note C2).
        command = 'true;x="$(cat <<<y' + sep + '/usr/bin/s?h -p 22 localhost id)"' + _OVERCAP_PAD
        assert is_denied(command) is not None, command


_LONG_MSG = "build report " * 100


class TestOverCapComputedChatMessageIsAllowed:
    """Past the twin-read cap, a computed value (`STAMP=$(date +%F)`) that reaches the product
    only as `chat -m` / `--message` DATA is allowed -- main's own mint floor, run on the fully
    spaced command with the computed value replaced by the worst-case `token`, reads no mint
    there (GPT 6.1 `deny_gate.py:1696`). A computed value reaching the verb or a bare argument
    is still refused. `_var_uses_are_benign_args` decides this with one mint-floor call, no twin
    read, fail-closed."""

    def test_a_computed_chat_message_past_the_cap_is_allowed(self):
        for flag in ("-m", "--message"):
            command = f'cd .;STAMP=$(date +%F); kirocrew chat {flag} "$STAMP {_LONG_MSG}"'
            assert len(command) > 1000
            assert is_denied(command) is None, flag

    @pytest.mark.parametrize(
        "use",
        [
            "kirocrew $STAMP",  # computed value is the product's own argument/verb
            "kirocrew chat $STAMP",  # a bare subcommand argument
            "kirocrew chat -m x $STAMP",  # a bare argument after the message
        ],
    )
    def test_a_computed_value_reaching_the_verb_or_a_bare_arg_is_refused(self, use):
        command = f"cd .;STAMP=$(date +%F); {use}" + _OVERCAP_PAD
        assert is_denied(command) is not None, use

    def test_the_mint_floor_runs_once_per_command_whatever_the_var_count(self, monkeypatch):
        # The product-argument check runs main's mint floor ONCE per command, with every Case-A
        # computed var replaced by `token` in a single pass -- not once per variable. A chain of
        # 400 computed vars each used as a product argument must still make exactly ONE
        # `_product_args_are_benign` call, so the over-cap check cannot go quadratic and stall the
        # event loop (the regression this count pin replaces a wall-clock bound for).
        from kiro_crew.security import shell_normalizer_glue as glue

        calls = {"n": 0}
        real = glue._product_args_are_benign

        def counted(text, case_a_vars):
            calls["n"] += 1
            return real(text, case_a_vars)

        monkeypatch.setattr(glue, "_product_args_are_benign", counted)
        chain = "true;A=1; " + "".join(f"X{i}=$(:); kirocrew $X{i}; " for i in range(400)) + "ls"
        assert len(chain) > 10000
        assert is_denied(chain) is not None  # a glued product mint chain stays refused
        assert calls["n"] == 1, calls["n"]


class TestComputedValueBoundToLaterSubstitutionIsAKnownGap:
    """`STAMP=$(date +%F); kirocrew chat -m "$STAMP"; : $(echo token)` is over-refused: under the
    twin-read cap the spaced-twin reader resolves `STAMP` across the glued separators to the
    later `: $(echo token)`, exactly as `origin/main`'s reader refuses BOTH spaced spellings of
    this command. The PR reproduces main's own spaced answer; clearing the typed spelling needs
    per-command computed-value attribution the twin reader does not model (GPT 6.1
    `deny_gate.py:1719`). Pinned at today's answer, not closed."""

    def test_a_computed_value_bound_to_a_later_substitution_is_refused(self):
        command = 'cd .;STAMP=$(date +%F); kirocrew chat -m "$STAMP"; : $(echo token)'
        assert is_denied(command) is not None


class TestShadowedCommandLocalPrefixKeepsTheSpacedTwin:
    """A `NAME=val <prog>` prefix is command-local (binds only that command) ONLY when `<prog>`
    is proven an ordinary command. When the line also carries a redefinition the reader sees --
    an `alias`/`hash`/`enable`/`command`, a `name()` function, or a PATH/ENV steer
    (`_could_shadow_benign_command`) -- `<prog>` may resolve to a special built-in that persists
    the prefix, so the prefix is not command-local and the spaced twin's mint verdict stands.
    Fail closed, no new list. An ordinary prefix with no such shadow stays command-local and
    allowed."""

    @pytest.mark.parametrize(
        "line",
        [
            "set -o posix\nalias n=:\ntrue;T=token n;kirocrew $T",
            "hash -p /bin/: n;true;T=token n;kirocrew $T",
            "n(){ :; };true;T=token n;kirocrew $T",
            "PATH=/tmp:$PATH;true;T=token n;kirocrew $T",
        ],
    )
    def test_a_shadowed_command_local_prefix_mint_is_refused(self, line):
        assert is_denied(line) is not None, line

    def test_an_ordinary_command_local_prefix_without_a_shadow_is_allowed(self):
        assert is_denied("true;T=token n;kirocrew chat -m hi") is None

    @pytest.mark.parametrize(
        "line",
        [
            "set -o posix\nBASH_ALIASES[n]=:\ntrue;T=token n;kirocrew $T",
            "set -o posix\nprintf -v 'BASH_ALIASES[n]' %s :\ntrue;T=token n;kirocrew $T",
            "set -o posix\nA=alias\n$A n=:\ntrue;T=token n;kirocrew $T",
            "set -o posix; A=alias; $A n=:; true;T=token n;kirocrew $T",
        ],
    )
    def test_a_prefix_after_a_newline_or_computed_command_is_not_local(self, line):
        # An alias of any spelling binds only a later input line, and a computed command word
        # can be `alias` itself, so neither leaves the prefix proven command-local.
        assert is_denied(line) is not None, line

    @pytest.mark.parametrize(
        "head",
        [
            "{ n(){ declare -g T=$T; }; }; ",
            "if :; then n(){ declare -g T=$T; }; fi; ",
            "while :; do n(){ declare -g T=$T; }; break; done; ",
            "( n(){ declare -g T=$T; }; ); ",
            "case x in x) n(){ declare -g T=$T; };; esac; ",
            "{ n(){ export T; }; }; ",
            "{ n(){ readonly T; }; }; ",
        ],
    )
    def test_a_function_inside_a_compound_command_keeps_the_prefix_not_local(self, head):
        # A group, subshell or compound keyword can hold a function body the shadow scan does
        # not read, so the prefix is not proven command-local (`_is_structurally_simple`).
        line = head + "true;T=token n;kirocrew $T"
        assert is_denied(line) is not None, line

    def test_a_plain_brace_group_without_a_shadow_is_allowed(self):
        assert is_denied("{ echo hi; }; true;T=1;echo $T") is None

    def test_a_multi_line_script_with_an_ordinary_prefix_is_allowed(self):
        assert is_denied("cd build\ntrue;FOO=1 make;kirocrew chat -m hi") is None
