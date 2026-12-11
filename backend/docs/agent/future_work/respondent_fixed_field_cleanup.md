# Respondent Fixed Field Cleanup

The Respondent domain model has a number of fixed fields - it's not working out to keep them as is, so we should remove them or repurpose them.

## Problems

- if you add a question with `field_key` "eligible" (or the other fixed field names) then it **has** to be required - you cannot make it optional.
- if you add a question with `field_key` "eligible" (or the other fixed field names) then it has other odd behaviour.

## Initial thinking

Broadly - all respondent data should be stored in `self.attributes` and we drop most of the fixed fields below. The ones we keep no longer come directly from the respondent data and so don't get in the way.

The fields I am thinking of are all in the below block (from the `__init__()` method)

```python
        self.external_id = external_id.strip()
        self.consent = consent
        self.stay_on_db = stay_on_db
        self.eligible = eligible
        self.can_attend = can_attend
        self.email = email.strip()
```

And then general attributes are stored in, with the validation call that often causes trouble.

```python
        self.attributes = attributes or {}
        validate_no_field_name_collisions(self.attributes.keys())
```

The validation call looks at `_RESERVED_FIELD_NAMES` - maybe we can make life easier. At least reducing the reserved names would be nice - though the export and import flatten the domain model attributes and the contents of the `.attributes` dict, so we probably need some reserved names.

### external_id

Has a purpose and is often filled in, so I think that can stay.

### email

This has real uses, but the actual field can be called `e_mail` or `email_address` - so having a fixed `email` field is not useful. We've already had to work around it a couple of times, looking for the question (respondent field schema instance) with `effective_field_type == FieldType.EMAIL` - look for `registration_email_field()` and its users.

Though note this only really works when the project manager sets up a registration page. If they import respondents (CSV ...) then they might not ever set the type of the fields.

Still we do want to refer to the email address sometimes, so having a field or property is useful. Options:

- property that finds the email address on the fly - if we don't have it, or it can't be found, return empty string
- when saving a Respondent we find the email address and save it in `.email` - a cached property, that means we can do db-based searches for the email address.

Related options:

- look for any field name that matches the case-insensitive regex `^e[-_ ]?mail` - if more than one take the shortest
- guessing could search attribute values for fields that match an email address regex.
- if there is more than one field that could be the email field, use the one with the shortest name as the one most likely to be the canonical one
- allow the project manager to define which field contains the email address, so we don't have to make a guess

### consent, eligible, can_attend

If coming from a registration form, these are normally required checkboxes - so the form cannot be submitted without checking them. So they will all be true for everyone who makes it to the database. So there is no need to give these special treatment - they can just be stored in `attributes`.

### stay_on_db

This has business logic associated with it (or will soon). We want to know who consented (when registering interest in one project) to be contacted about other projects in future - and so we can keep their details long term.

But from observing use of the system, the field name isn't being set - one example of a field name I saw is `please_also_inform_me_of_similar_events_in_the_future_do_not_delete_my_details_after_this_event` - generated from the question and not going to match `stay_on_db`.

So it seems we should probably move to having a way for the project manager to say "question X is the field that allows us to keep that respondent in the database" - the service layer can then set `stay_on_db` directly while the original field is just in `attributes`. Though as with other fields, we could try to guess to reduce the number of things the user has to explicitly tell us. Or maybe this is an advanced thing that will normally be set up in a template for organisations that will actually use this feature.

## Related

Don't have to decide now, but these thoughts come up too.

### field_key editing

Should we allow the question `field_key` to be updated? It is generally autoset - but can currently be manually set on creation, but not later. If there are already respondents using it when a change is made, we could update the attributes of them all.

### Define which questions mean particular things the business logic needs

Do we have a generic way of the project manager defining what question should be used for particular purposes where we have business logic that needs to know. Examples:

- the external_id - it's not too bad now
- email
- stay_on_db
- address fields - used for `check_same_address` in selection and for the address check
- postcode/zipcode can be useful for some particular purposes

This can be for both questions on the registration form and for imported data. Or even for a mix.

We can still make reasonable guesses and/or have reasonable defaults.

And there may well be more in the future.
