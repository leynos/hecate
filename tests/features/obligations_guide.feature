Feature: Published production obligation examples
  Scenario: The published collector meets its obligations
    Given the published obligation example
    When Hecate checks the published collector
    Then every mode is evidenced

  Scenario: Constructing a worker without entering it fails
    Given the published obligation example
    And the collector only constructs the log worker
    When Hecate checks the published collector
    Then the published missing line is reported first
