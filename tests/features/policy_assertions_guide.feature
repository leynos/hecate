Feature: Published policy assertion examples
  Scenario: The published policy satisfies its own assertions
    Given the published policy assertion example
    When Hecate checks the published policy
    Then the published policy passes

  Scenario: Widening the published policy fails without a source import
    Given the published policy assertion example
    And the application group also allows adapters
    When Hecate checks the published policy
    Then the published failure line is the whole report

  Scenario: The published workflow checks the pull request head
    Given the published workflow example
    Then the workflow runs Hecate against the pull request head
