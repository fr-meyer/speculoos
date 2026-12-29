from __future__ import annotations

import argparse
import unittest

from speculoos.command_registry import (
    COMMAND_REGISTRY_INTERFACE_VERSION,
    CommandRegistry,
    CommandSpec,
    build_ritournelle_registry,
)


class CommandRegistryTests(unittest.TestCase):
    def test_registry_installs_commands_in_stable_order(self) -> None:
        registry = CommandRegistry()
        registry.register(CommandSpec("zeta", "zeta command", lambda parser: None, lambda args: 7))
        registry.register(CommandSpec("alpha", "alpha command", lambda parser: None, lambda args: 3))

        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers(dest="command")
        registry.install(subparsers)

        self.assertEqual(registry.interface_version, COMMAND_REGISTRY_INTERFACE_VERSION)
        self.assertEqual(registry.names(), ("alpha", "zeta"))
        self.assertEqual(parser.parse_args(["alpha"])._command_handler(argparse.Namespace()), 3)

    def test_duplicate_registration_is_rejected(self) -> None:
        registry = CommandRegistry()
        spec = CommandSpec("alpha", "alpha command", lambda parser: None, lambda args: 0)
        registry.register(spec)
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register(spec)

    def test_dispatch_uses_registered_handler(self) -> None:
        registry = CommandRegistry()
        registry.register(CommandSpec("alpha", "alpha command", lambda parser: None, lambda args: 9))
        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers(dest="command")
        registry.install(subparsers)
        self.assertEqual(registry.dispatch(parser.parse_args(["alpha"])), 9)
        self.assertIsNone(registry.dispatch(argparse.Namespace()))

    def test_nested_ritournelle_subcommands_are_independently_registerable(self) -> None:
        registry = build_ritournelle_registry(lambda parser: parser.add_argument("--repo"))
        registry.register(
            CommandSpec(
                "future",
                "future command",
                lambda parser: parser.add_argument("--flag", action="store_true"),
                lambda args: 11 if args.flag else 10,
            )
        )
        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers(dest="ritournelle_command")
        registry.install(subparsers)

        self.assertEqual(registry.names(), ("future", "project-init", "recover", "run", "step"))
        args = parser.parse_args(["future", "--flag"])
        self.assertEqual(registry.dispatch(args), 11)


if __name__ == "__main__":
    unittest.main()
