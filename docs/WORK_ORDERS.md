# One work order for one bottle

A work order describes the product the customer wants. It travels with
one ID so the dispatcher, station and customer can refer to the same job.
The current implementation validates the request and previews the recipe.
The website still previews orders separately.

## Demo 1. Validate LAB-001 offline

From the root of the liquid personalization repository, run these commands
in Bash with Python 3.11 or newer. They require no services or equipment.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_work_order.py'
PYTHONPATH=src python -B examples/work_order_demo.py
```

The [demo](../examples/work_order_demo.py) constructs an order using the
customer form's field names and compares it with [LAB-001](../examples/LAB-001.json).
It then serializes and reads the order again. A pass confirms the same
product request survived both conversions. It sends no HTTP request.

## Version 1

| Field | Example | Rule |
|---|---|---|
| schema_version | 1 | Integer version of the message |
| order_id | LAB-001 | Case-sensitive ID, 1 to 64 characters, starts with an ASCII letter or digit, then letters, digits, underscores or hyphens |
| volume_ml | 250 | Integer millilitres, one of 100, 250 or 500 from the current menu |
| color_hex | #33AAFF | Six hexadecimal digits after #, stored in uppercase |
| label_text | Sample 1 | One printable line, trimmed and nonblank |

The application supplies the ID separately from the three customer fields.
LAB-001 is a fixed example. The ID format is a software convention. Menu
sizes do not establish the physical capacity of a station. A JSON message
must contain exactly these five fields, each once. An order cannot select
a device, a control architecture or a role.

[WorkOrder](../src/liquid_personalization_app/work_order.py) converts the form's
volume string to an integer and maps color to color_hex. Its preview uses the
existing [recipe calculation](../src/liquid_personalization_app/recipe.py).
For LAB-001 the rgb-base-v1 estimate is 21.43 mL red, 71.43 mL green,
107.14 mL blue and 50.00 mL base. This model estimates quantities. Actual
colour matching, dispensing and labelling remain unverified.

## Next integration boundary

The future submit action should assign an ID once. The MES should persist
the request, recipe version and status before dispatch. A retry of an
identical normalized order should return the stored status. Reusing an ID
for a different product should be rejected. Neither path should start a
second fill. These protections require persistent state and are not part of
this offline validator.

The MES will select a capable station. The station will own the sequence
or delegate decisions to a PLC. Validation alone cannot establish acceptance,
bottle presence or completion.
