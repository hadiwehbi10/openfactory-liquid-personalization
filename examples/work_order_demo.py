"""Read LAB-001 and compare it with the same request from customer form values."""

from pathlib import Path

from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


def main() -> None:
    text = Path(__file__).with_name("LAB-001.json").read_text(encoding="utf-8")
    order = WorkOrder.from_json(text)
    form = WorkOrder.from_form(
        order_id="LAB-001", color="#33aaff", volume_ml="250", label_text="Sample 1"
    )
    if form != order or WorkOrder.from_json(form.to_json()) != order:
        raise RuntimeError("Form and JSON order differ")
    recipe = order.preview_recipe()
    if recipe.total_ml != order.volume_ml:
        raise RuntimeError("Recipe volume differs from the request")
    print(order.to_json())
    print(f"Preview ({RECIPE_VERSION}) in mL | red {recipe.red_ml:.2f} | "
          f"green {recipe.green_ml:.2f} | blue {recipe.blue_ml:.2f} | base {recipe.base_ml:.2f}")
    print("WORK ORDER: PASS | form and JSON agree | no dispatch")


if __name__ == "__main__":
    main()
