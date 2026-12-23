Feature: Published literal import examples
  Scenario: The marked guide examples identify a forbidden adapter
    Given the published literal import examples
    When Hecate checks the published Python example
    Then the documented adapter dependency is rejected
