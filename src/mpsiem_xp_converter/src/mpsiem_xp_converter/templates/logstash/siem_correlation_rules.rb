{# templates/siem_correlation_rules.rb #}
require "xp_lib"

class TableFunctions
  def initialize(tables_data)
    @objects = tables_data
  end

  def search(table_name)
    table = @objects[table_name]
    return true if table.nil?
    return table.any? { |item| yield(item) }
  end
end

def register(params)
  @tables = TableFunctions.new(
    {
{{tables_data}}
    }
  )
end

def filter(event)
  begin
{{ruby_code}}
  rescue
    event.tag("not_drop")
    event.tag("failed_correlation")
  end
  [event]
end
