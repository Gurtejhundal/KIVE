from rates import discount


def calculate_payment(amount):
    return amount - discount(amount)


def report():
    return "unrelated"
