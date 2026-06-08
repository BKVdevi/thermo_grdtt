# CPROPEP/ProPEP input template.
# This template is intentionally simple because public ProPEP/CPROPEP builds use
# different input syntaxes. Edit this file to match your binary if the first run
# does not parse. Available placeholders:
#   {fuel_propep}, {oxidizer_propep}, {fuel}, {oxidizer}, {of}, {alpha},
#   {pc_atm}, {pe_atm}, {pc_bar}, {pe_bar}, {pc_pa}, {pe_pa}, {eps}

# Mixture by mass, normalized to fuel=1:
{fuel_propep} 1.0
{oxidizer_propep} {of}

# State:
Pc_atm {pc_atm}
Pe_atm {pe_atm}
OF {of}
alpha {alpha}
