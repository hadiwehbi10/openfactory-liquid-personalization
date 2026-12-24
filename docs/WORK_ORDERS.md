# One work order for one bottle

A work order describes the product the customer wants. It travels with
one ID so the dispatcher, station and customer can refer to the same job.
The offline implementation validates, previews and registers a request.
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

## Demo 2. Register one order and retry it

From the same repository root, run the register tests and the offline demo.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_order_register.py'
PYTHONPATH=src python -B examples/order_register_demo.py
```

A separate Python process registers LAB-001 in a temporary SQLite file
and exits. The parent reopens the file, verifies the receipt and exercises
both retry cases. The demo removes the temporary database when it finishes.

| Request | Expected outcome |
|---|---|
| New ID | Save one record with status RECEIVED, UTC time, normalized request, recipe and recipe version |
| Same ID and same normalized product | Return the stored record and current status without recalculating the recipe |
| Same ID and different volume, colour or label | Raise OrderConflict and preserve the original |
| Different ID and same product | Register a separate order |

[OrderRegister](../src/liquid_personalization_app/order_register.py) uses
the order ID as the database primary key. A write transaction covers both
lookup and insertion. Concurrent submissions to the same local file therefore
cannot both create the same ID. Registration errors propagate to the caller.
Use get(order_id) for read-only status queries. An unknown ID returns None.

## Storage and identity

RECEIVED means the request was saved. It says nothing about station
acceptance or physical execution. The website is still preview-only.
The future submit action must reuse the same ID across retries. A fresh
ID on each click could create multiple orders for the same intended bottle.

The register requires the same database file across runs. An application
deployment needs persistent storage outside the disposable container.
Opening a new path initializes an empty register. A missing file during a
request raises an error. A temporary demo database is unsuitable for live use.

## Demo 3. Dispatch one FillBottle request

The manufacturing execution system (MES) decides whether the one configured
station can take a registered order. The station will decide how to fill it.
The [demo station](../examples/mes_dispatch_demo.py) records requests and
acknowledges them in memory. It has no actuator, PLC or OpenFactory connection.

Run from the repository root. The example removes its temporary database on exit.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_mes_dispatch.py'
PYTHONPATH=src python -B examples/mes_dispatch_demo.py
```

| Order | Decision | Station calls so far |
|---|---|---|
| LAB-001, 250 mL | Station accepts the request | 1 |
| LAB-001 after reopening the database | Return the saved decision | 1 |
| LAB-002, 500 mL | Reject the unsupported size | 1 |
| LAB-003, 250 mL | Leave it RECEIVED while LAB-001 occupies the station | 1 |

The demo station advertises only 250 mL and rgb-base-v1. The menu allows
more sizes. These are example capabilities, independent of lab equipment.
The request includes label text as product data. The demo does not verify
labelling, colour, bottle presence or dispensed volume.

### Follow the handoff

1. [dispatch](../src/liquid_personalization_app/mes.py) takes an existing
   order ID. The application provides the station independently of the order.
2. [OrderRegister](../src/liquid_personalization_app/order_register.py) checks
   the saved order against the station's advertised sizes and recipe versions
   and reserves the single slot in SQLite. The reservation commits before
   calling the station. The station ID, decision time and note survive reopening.
3. The MES hands over a FillBottle request with the original order and stored
   recipe. Only a matching order ID, station ID and Boolean decision can
   acknowledge or decline it. No motor or pump operations appear in the MES.

### What a retry can do

- RECEIVED means the order has no assignment yet. A busy station leaves it
  here until another explicit dispatch attempt. There is no background worker.
- DISPATCHING means a reservation exists. If interrupted, the request might
  have reached the station. A restart cannot establish that from SQLite alone.
- ACCEPTED means the station acknowledged the job. The slot remains occupied.
- REJECTED means the capability check failed or the station explicitly declined.
  The saved note distinguishes these cases. A rejected job holds no slot.
- UNKNOWN means an acknowledgement was invalid or a station call failed.
  The original exception propagates after the register records the uncertainty.

A retry cannot resend a reserved job. Unresolved DISPATCHING and UNKNOWN
states block further work until reconciled. This favours avoiding duplicate
requests over automatic recovery, even if a crash happened before sending.
All callers must use the same database. There is no guarantee of exactly
one physical fill. The next integration needs station-side job tracking,
completion evidence and reconciliation before releasing the slot.
