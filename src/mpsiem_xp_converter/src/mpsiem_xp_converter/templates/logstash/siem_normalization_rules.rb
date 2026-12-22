{# templates/siem_normalization_rules.rb #}

require "mpsiem_xp_mapper"

def register(params)
    normalizer = MPSiemXpMapper::LogstashNormalizer.new
{% for rule in normalization_rules %}
    # id: {{ rule.id }} name: {{ rule.name }}
    normalizer.add_rule({{ rule.pattern }}, proc { |event| {{ rule.condition }} }) do |event|
        {{ rule.ruby_code }}
        event.set("normalization_rule", "{{rule.name}}")
        event
    rescue StandardError
        event
    end
{% endfor %}
    normalizer.compile!
    @normalizer = normalizer
end

def filter(event)
    normalized_event = @normalizer.normalize(event)

    [normalized_event]
end
