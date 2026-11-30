def requested(lines):
    quantities = {}
    for sku, count in lines:
        quantities[sku.upper()] = count
    return quantities
