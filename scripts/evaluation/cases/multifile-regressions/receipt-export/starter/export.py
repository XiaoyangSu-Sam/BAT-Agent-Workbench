from amounts import amount_text


def receipt_csv(rows):
    lines = ["customer,amount"]
    for customer, amount in rows:
        lines.append(customer + "," + amount_text(amount))
    return "\n".join(lines) + "\n"
