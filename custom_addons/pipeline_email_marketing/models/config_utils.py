def get_config_param(env, key, default=""):
    """Read an ir.config_parameter value safely across Odoo <20 and Odoo 20+."""
    ICP = env["ir.config_parameter"].sudo()
    if hasattr(ICP, "get_param"):
        val = ICP.get_param(key)
        return val if val not in (None, False) else default
    rec = ICP.search([("key", "=", key)], limit=1)
    if rec and rec.value not in (None, False):
        return rec.value
    return default


def set_config_param(env, key, value):
    """Write an ir.config_parameter value safely across Odoo <20 and Odoo 20+."""
    ICP = env["ir.config_parameter"].sudo()
    if hasattr(ICP, "set_param"):
        return ICP.set_param(key, value)
    rec = ICP.search([("key", "=", key)], limit=1)
    if value is False or value is None:
        if rec:
            rec.unlink()
        return True
    str_val = str(value)
    if rec:
        rec.write({"value": str_val})
    else:
        ICP.create({"key": key, "value": str_val})
    return True
