# One exception hierarchy, importable from the domain

Turned up while fixing the auto-reply test send (branch
`fix/email-template-undefined-attributes`), which had to add a domain exception,
`EmailTemplateRenderError`, outside the hierarchy. Written to be pasted into an
issue.

## Problem

`OpenDLPError`, its `user_msg()`, and the `CuratedMessage` mixin that decides
whether a message is safe to show all live in `service_layer/exceptions.py`.
The domain must not import the service layer, so a domain exception cannot join
the hierarchy. Each one that needs a message for the user re-implements the
idea by hand: `RegistrationPageNotReady` and `EmailTemplateRenderError` both
inherit straight from `Exception` and define their own `user_msg()` returning
`str(self)`, with a docstring explaining why they can't use the mixin.

That has three costs:

- **"Is this safe to show?" can't be answered from the class.** For anything
  in the `OpenDLPError` tree it can: without `CuratedMessage`, `user_msg()`
  returns a generic message. A hand-written `user_msg()` on a bare `Exception`
  side-steps that rule, and nothing checks it.
- **There is no catch-all for our own errors.** A route that wants to handle
  "any error OpenDLP raised on purpose" can't, because about twenty of them are
  not `OpenDLPError`s. It falls back to `except Exception`, which also catches
  bugs, and to a generic message.
- **Specific exceptions are scattered.** Some are in `service_layer/exceptions.py`,
  others are defined next to the code that raises them.

## What is outside the hierarchy today

Inheriting from `Exception`, `ValueError` or similar rather than `OpenDLPError`
(from `grep -rnE "^class \w+\((Exception|ValueError)\)" src/opendlp`):

| Layer | Exceptions |
|---|---|
| domain | `EmailTemplateRenderError`, `RegistrationPageNotReady`, `DocumentValidationError`, `ImageValidationError` (`Exception`); `FixedFieldError`, `DerivedFieldError`, `TargetLinkedFieldError`, `InvalidSlug`, `SlugError` (`ValueError`) |
| service layer | `RegistrationClosedError`, `RegistrationNotFoundError`, `SelectionReportError`, `TwoFactorSetupError`, `TwoFactorVerificationError`, `EventChainError`, `UnitOfWorkError` |
| adapters, config | `DatabaseError`, `ExportTargetError`, `InvalidConfig` |
| entrypoints | `TimingTooFastError` (`ValueError`) |

Also outside `service_layer/exceptions.py` but inside the hierarchy:
`AddressCheckError`, `TaskDispatchError`, `TargetLinkedError`, `TargetsNotSaved`.

## Proposal

1. **Move the base to the domain.** Put `OpenDLPError`, `CuratedMessage` and
   `HasCuratedMessage` in `domain/exceptions.py`. The domain is the bottom
   layer, so everything can import from there. The move is possible because
   their only dependency, `opendlp.translations`, is already imported by
   domain code. Re-export all three from `service_layer/exceptions.py`, as is
   already done for `RegistrationPageNotReady`, so existing imports keep
   working.
2. **Add a `DomainError(OpenDLPError)`** next to `ServiceLayerError`. Move the
   domain's exceptions into `domain/exceptions.py`, inheriting from it, and
   drop their hand-written `user_msg()` in favour of `CuratedMessage`.
3. **Collect the service layer's stragglers** into `service_layer/exceptions.py`
   under `ServiceLayerError`.
4. **Then `except OpenDLPError`** becomes a real catch-all for errors we raise
   on purpose. Its `user_msg()` is still generic unless the class opts in, so a
   catch-all shows nothing it shouldn't.

## Things to decide or watch

- **The `ValueError` subclasses.** About 80 `except ValueError` clauses in
  `src/` could today be catching `FixedFieldError`, `InvalidSlug` and the rest
  as ordinary `ValueError`s. Changing their base changes what those clauses
  catch. Either keep `ValueError` as a second base
  (`class InvalidSlug(DomainError, ValueError)`) or audit every clause first.
  The second base is the safer first step.
- **Where the messages come from.** A domain exception's message, such as
  `EmailTemplateRenderError`'s, can include Jinja's or Python's own words.
  Marking it `CuratedMessage` asserts that's fine to show, which is a judgement
  per class, not something to apply in bulk.
- **Adapters and config.** Should `DatabaseError`, `ExportTargetError` and
  `InvalidConfig` join? They are infrastructure failures rather than errors the
  user can do anything about, and `InvalidConfig` is raised before the app
  exists. Probably not, or only under a separate `AdapterError` that is never
  curated.
- **The entrypoint's `TimingTooFastError`** is local control flow inside the
  registration blueprint; it probably stays where it is.
- **Not a replacement for the outer `except Exception`.** Jinja, SQLAlchemy and
  plain bugs still raise non-`OpenDLPError`s. Routes keep their outer handler,
  which logs the real error and shows a generic message. See also
  `app_level_error_handlers.md`, which would handle `InsufficientPermissions`
  and `NotFoundError` once for the whole app; a hierarchy that includes the
  domain makes a handler for `OpenDLPError` possible there too.
- **A check to keep it that way.** `scripts/check_architecture.py` could fail on
  a new `class X(Exception)` under `src/opendlp/domain` or
  `src/opendlp/service_layer`, as it already fails on other conventions.
