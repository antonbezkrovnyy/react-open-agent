{# templates/siem_cnormalization_rules_empty.rb #}

def register(params)
end

def filter(event)
    event.tag("not_drop")

    [event]
end
