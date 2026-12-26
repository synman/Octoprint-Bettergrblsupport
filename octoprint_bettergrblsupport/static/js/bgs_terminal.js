$(function () {
    function BgsTerminalViewModel(viewModels) {
      var self = this;

      self.terminal = viewModels[0];
      self.settings = viewModels[1];

      self.saving = false;
      self.saveAgain = false;

      // one save at a time: OctoPrint can store two that overlap in the wrong order, and a tick is lost.
      // a change made while one runs is saved when it is done
      self.saveActiveFilters = function() {
        if (self.saving) {
          self.saveAgain = true;
          return;
        }

        self.saving = true;
        self.saveAgain = false;
        self.settings.settings.plugins.bettergrblsupport.activeFilters(self.terminal.activeFilters().slice());

        self.settings.saveData().always(function() {
          self.saving = false;
          if (self.saveAgain) self.saveActiveFilters();
        });
      };

      self.onBeforeBinding = function() {
        self.terminal.activeFilters(self.settings.settings.plugins.bettergrblsupport.activeFilters());

        self.terminal.activeFilters.subscribe(self.saveActiveFilters);
      }
    };

    OCTOPRINT_VIEWMODELS.push([
        BgsTerminalViewModel,
        ["terminalViewModel","settingsViewModel"],
        []
    ]);
});
